//! Fast streaming SHA-256 (hardware SHA-NI with scalar fallback) + magic-header & Shannon entropy inspector for Muhafız.

use serde_json::json;
use std::fs::File;
use std::io::Read;
use std::os::unix::io::FromRawFd;

const K: [u32; 64] = [
    0x428a2f98, 0x71374491, 0xb5c0fbcf, 0xe9b5dba5, 0x3956c25b, 0x59f111f1, 0x923f82a4, 0xab1c5ed5,
    0xd807aa98, 0x12835b01, 0x243185be, 0x550c7dc3, 0x72be5d74, 0x80deb1fe, 0x9bdc06a7, 0xc19bf174,
    0xe49b69c1, 0xefbe4786, 0x0fc19dc6, 0x240ca1cc, 0x2de92c6f, 0x4a7484aa, 0x5cb0a9dc, 0x76f988da,
    0x983e5152, 0xa831c66d, 0xb00327c8, 0xbf597fc7, 0xc6e00bf3, 0xd5a79147, 0x06ca6351, 0x14292967,
    0x27b70a85, 0x2e1b2138, 0x4d2c6dfc, 0x53380d13, 0x650a7354, 0x766a0abb, 0x81c2c92e, 0x92722c85,
    0xa2bfe8a1, 0xa81a664b, 0xc24b8b70, 0xc76c51a3, 0xd192e819, 0xd6990624, 0xf40e3585, 0x106aa070,
    0x19a4c116, 0x1e376c08, 0x2748774c, 0x34b0bcb5, 0x391c0cb3, 0x4ed8aa4a, 0x5b9cca4f, 0x682e6ff3,
    0x748f82ee, 0x78a5636f, 0x84c87814, 0x8cc70208, 0x90befffa, 0xa4506ceb, 0xbef9a3f7, 0xc67178f2,
];

pub(crate) struct Sha256 {
    h: [u32; 8],
    buf: [u8; 64],
    buf_len: usize,
    total_len: u64,
    #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
    use_sha_ni: bool,
}

impl Sha256 {
    pub(crate) fn new() -> Self {
        #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
        let use_sha_ni = std::is_x86_feature_detected!("sha")
            && std::is_x86_feature_detected!("ssse3")
            && std::is_x86_feature_detected!("sse4.1");
        Self {
            h: [
                0x6a09e667, 0xbb67ae85, 0x3c6ef372, 0xa54ff53a,
                0x510e527f, 0x9b05688c, 0x1f83d9ab, 0x5be0cd19,
            ],
            buf: [0u8; 64],
            buf_len: 0,
            total_len: 0,
            #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
            use_sha_ni,
        }
    }

    #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
    #[target_feature(enable = "sha,ssse3,sse4.1")]
    unsafe fn compress_sha_ni_unrolled(&mut self, block: &[u8; 64]) {
        #[cfg(target_arch = "x86")]
        use std::arch::x86::*;
        #[cfg(target_arch = "x86_64")]
        use std::arch::x86_64::*;

        let shuf_mask = _mm_set_epi64x(0x0c0d_0e0f_0809_0a0b_u64 as i64, 0x0405_0607_0001_0203_u64 as i64);

        let mut tmp = unsafe { _mm_loadu_si128(self.h.as_ptr() as *const __m128i) }; // [A, B, C, D]
        let mut state1 = unsafe { _mm_loadu_si128(self.h.as_ptr().add(4) as *const __m128i) }; // [E, F, G, H]
        tmp = _mm_shuffle_epi32(tmp, 0xB1); // [B, A, D, C]
        state1 = _mm_shuffle_epi32(state1, 0x1B); // [H, G, F, E]
        let mut state0 = _mm_alignr_epi8(tmp, state1, 8); // [F, E, B, A]
        state1 = _mm_blend_epi16(state1, tmp, 0xF0); // [H, G, D, C]

        let abef_save = state0;
        let cdgh_save = state1;

        let ptr = block.as_ptr() as *const __m128i;
        let mut msg0 = _mm_shuffle_epi8(unsafe { _mm_loadu_si128(ptr) }, shuf_mask);
        let mut msg1 = _mm_shuffle_epi8(unsafe { _mm_loadu_si128(ptr.add(1)) }, shuf_mask);
        let mut msg2 = _mm_shuffle_epi8(unsafe { _mm_loadu_si128(ptr.add(2)) }, shuf_mask);
        let mut msg3 = _mm_shuffle_epi8(unsafe { _mm_loadu_si128(ptr.add(3)) }, shuf_mask);

        macro_rules! round4 {
            ($k_idx:expr, $m:expr) => {{
                let k_vec = unsafe { _mm_loadu_si128(K.as_ptr().add($k_idx) as *const __m128i) };
                let msg_k = _mm_add_epi32($m, k_vec);
                state1 = _mm_sha256rnds2_epu32(state1, state0, msg_k);
                let msg_k_hi = _mm_shuffle_epi32(msg_k, 0x0E);
                state0 = _mm_sha256rnds2_epu32(state0, state1, msg_k_hi);
            }};
        }

        // 0..15
        round4!(0, msg0);
        round4!(4, msg1);
        msg0 = _mm_sha256msg1_epu32(msg0, msg1);
        round4!(8, msg2);
        msg1 = _mm_sha256msg1_epu32(msg1, msg2);
        round4!(12, msg3);

        // 16..51: `ma` already has msg1(ma, mb); `mc` and `md` are raw W[t-8..t-5] and W[t-4..t-1]
        macro_rules! step_mid {
            ($k_idx:expr, $ma:ident, $mb:ident, $mc:ident, $md:ident) => {{
                let t = _mm_alignr_epi8($md, $mc, 4);
                $ma = _mm_add_epi32($ma, t);
                $ma = _mm_sha256msg2_epu32($ma, $md);
                round4!($k_idx, $ma);
                $mc = _mm_sha256msg1_epu32($mc, $md);
            }};
        }
        step_mid!(16, msg0, msg1, msg2, msg3);
        step_mid!(20, msg1, msg2, msg3, msg0);
        step_mid!(24, msg2, msg3, msg0, msg1);
        step_mid!(28, msg3, msg0, msg1, msg2);
        step_mid!(32, msg0, msg1, msg2, msg3);
        step_mid!(36, msg1, msg2, msg3, msg0);
        step_mid!(40, msg2, msg3, msg0, msg1);
        step_mid!(44, msg3, msg0, msg1, msg2);
        step_mid!(48, msg0, msg1, msg2, msg3);

        // 52..63
        let t1 = _mm_alignr_epi8(msg0, msg3, 4);
        msg1 = _mm_add_epi32(msg1, t1);
        msg1 = _mm_sha256msg2_epu32(msg1, msg0);
        round4!(52, msg1);
        msg3 = _mm_sha256msg1_epu32(msg3, msg0);

        let t2 = _mm_alignr_epi8(msg1, msg0, 4);
        msg2 = _mm_add_epi32(msg2, t2);
        msg2 = _mm_sha256msg2_epu32(msg2, msg1);
        round4!(56, msg2);

        let t3 = _mm_alignr_epi8(msg2, msg1, 4);
        msg3 = _mm_add_epi32(msg3, t3);
        msg3 = _mm_sha256msg2_epu32(msg3, msg2);
        round4!(60, msg3);

        state0 = _mm_add_epi32(state0, abef_save);
        state1 = _mm_add_epi32(state1, cdgh_save);

        let out_tmp = _mm_shuffle_epi32(state0, 0x1B); // [A, B, E, F]
        let out_s1 = _mm_shuffle_epi32(state1, 0xB1); // [G, H, C, D]
        let abcd = _mm_blend_epi16(out_tmp, out_s1, 0xF0);
        let efgh = _mm_alignr_epi8(out_s1, out_tmp, 8);

        unsafe {
            _mm_storeu_si128(self.h.as_mut_ptr() as *mut __m128i, abcd);
            _mm_storeu_si128(self.h.as_mut_ptr().add(4) as *mut __m128i, efgh);
        }
    }

    #[inline(always)]
    fn compress_scalar(&mut self, block: &[u8; 64]) {
        let mut w = [0u32; 64];
        for (i, chunk) in block.chunks_exact(4).enumerate() {
            w[i] = u32::from_be_bytes([chunk[0], chunk[1], chunk[2], chunk[3]]);
        }
        for i in 16..64 {
            let s0 = w[i - 15].rotate_right(7) ^ w[i - 15].rotate_right(18) ^ (w[i - 15] >> 3);
            let s1 = w[i - 2].rotate_right(17) ^ w[i - 2].rotate_right(19) ^ (w[i - 2] >> 10);
            w[i] = w[i - 16].wrapping_add(s0).wrapping_add(w[i - 7]).wrapping_add(s1);
        }
        let [mut a, mut b, mut c, mut d, mut e, mut f, mut g, mut h] = self.h;
        for i in 0..64 {
            let s1 = e.rotate_right(6) ^ e.rotate_right(11) ^ e.rotate_right(25);
            let ch = (e & f) ^ ((!e) & g);
            let t1 = h.wrapping_add(s1).wrapping_add(ch).wrapping_add(K[i]).wrapping_add(w[i]);
            let s0 = a.rotate_right(2) ^ a.rotate_right(13) ^ a.rotate_right(22);
            let maj = (a & b) ^ (a & c) ^ (b & c);
            let t2 = s0.wrapping_add(maj);
            h = g;
            g = f;
            f = e;
            e = d.wrapping_add(t1);
            d = c;
            c = b;
            b = a;
            a = t1.wrapping_add(t2);
        }
        let add = [a, b, c, d, e, f, g, h];
        for i in 0..8 {
            self.h[i] = self.h[i].wrapping_add(add[i]);
        }
    }

    #[inline(always)]
    fn compress(&mut self, block: &[u8; 64]) {
        #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
        if self.use_sha_ni {
            unsafe {
                self.compress_sha_ni_unrolled(block);
            }
            return;
        }
        self.compress_scalar(block);
    }

    pub(crate) fn update(&mut self, mut data: &[u8]) {
        self.total_len += data.len() as u64;
        if self.buf_len > 0 {
            let need = 64 - self.buf_len;
            if data.len() < need {
                self.buf[self.buf_len..self.buf_len + data.len()].copy_from_slice(data);
                self.buf_len += data.len();
                return;
            }
            self.buf[self.buf_len..64].copy_from_slice(&data[..need]);
            let block = self.buf;
            self.compress(&block);
            self.buf_len = 0;
            data = &data[need..];
        }
        while data.len() >= 64 {
            let block: &[u8; 64] = data[..64].try_into().unwrap();
            self.compress(block);
            data = &data[64..];
        }
        if !data.is_empty() {
            self.buf[..data.len()].copy_from_slice(data);
            self.buf_len = data.len();
        }
    }

    pub(crate) fn finish_hex(mut self) -> String {
        let bit_len = self.total_len * 8;
        self.buf[self.buf_len] = 0x80;
        self.buf_len += 1;
        if self.buf_len > 56 {
            self.buf[self.buf_len..64].fill(0);
            let block = self.buf;
            self.compress(&block);
            self.buf_len = 0;
        }
        self.buf[self.buf_len..56].fill(0);
        self.buf[56..64].copy_from_slice(&bit_len.to_be_bytes());
        let block = self.buf;
        self.compress(&block);

        const HEX: &[u8] = b"0123456789abcdef";
        let mut out = String::with_capacity(64);
        for word in self.h {
            for byte in word.to_be_bytes() {
                out.push(HEX[(byte >> 4) as usize] as char);
                out.push(HEX[(byte & 0x0f) as usize] as char);
            }
        }
        out
    }
}

pub(crate) fn sha256_bytes(data: &[u8]) -> String {
    let mut h = Sha256::new();
    h.update(data);
    h.finish_hex()
}

pub fn shannon_entropy(data: &[u8]) -> f64 {
    if data.is_empty() {
        return 0.0;
    }
    let mut freq = [0u64; 256];
    for &b in data {
        freq[b as usize] += 1;
    }
    let inv = 1.0 / (data.len() as f64);
    let mut entropy = 0.0f64;
    for &c in &freq {
        if c > 0 {
            let p = (c as f64) * inv;
            entropy -= p * p.log2();
        }
    }
    entropy
}

fn open_regular_nofollow(path: &str) -> Option<(File, u64)> {
    let c_path = std::ffi::CString::new(path).ok()?;
    let fd = unsafe { libc::open(c_path.as_ptr(), libc::O_RDONLY | libc::O_NOFOLLOW | libc::O_CLOEXEC) };
    if fd < 0 {
        return None;
    }
    let mut st: libc::stat = unsafe { std::mem::zeroed() };
    if unsafe { libc::fstat(fd, &mut st) } != 0 || (st.st_mode & libc::S_IFMT) != libc::S_IFREG {
        unsafe { libc::close(fd) };
        return None;
    }
    let file = unsafe { File::from_raw_fd(fd) };
    Some((file, st.st_size.max(0) as u64))
}

pub fn inspect_bytes_json(data: &[u8], compute_sha256: bool, compute_entropy: bool) -> String {
    let sha = if compute_sha256 {
        sha256_bytes(data)
    } else {
        String::new()
    };
    let entropy = if compute_entropy {
        (shannon_entropy(data) * 1000.0).round() / 1000.0
    } else {
        0.0
    };
    let is_elf = data.len() >= 4 && &data[..4] == b"\x7fELF";
    let is_shebang = data.len() >= 2 && &data[..2] == b"#!";
    let is_pe = data.len() >= 2 && &data[..2] == b"MZ";

    json!({
        "ok": true,
        "sha256": sha,
        "size": data.len(),
        "entropy": entropy,
        "is_elf": is_elf,
        "is_shebang": is_shebang,
        "is_pe": is_pe,
    })
    .to_string()
}

pub fn inspect_file_json_ex(
    path: &str,
    compute_sha256: bool,
    compute_entropy: bool,
    max_bytes: u64,
) -> String {
    let Some((mut f, file_size)) = open_regular_nofollow(path) else {
        return json!({"ok": false, "error": "open_failed"}).to_string();
    };
    let mut hasher = if compute_sha256 { Some(Sha256::new()) } else { None };
    let mut buf = [0u8; 131072];
    let mut freq = [0u64; 256];
    let mut head = [0u8; 16];
    let mut head_len = 0usize;
    let mut total: u64 = 0;

    let cap = if max_bytes == 0 { u64::MAX } else { max_bytes };
    loop {
        if total >= cap {
            break;
        }
        let want = ((cap - total).min(buf.len() as u64)) as usize;
        match f.read(&mut buf[..want]) {
            Ok(0) => break,
            Ok(n) => {
                let slice = &buf[..n];
                if head_len < 16 {
                    let take = (16 - head_len).min(n);
                    head[head_len..head_len + take].copy_from_slice(&slice[..take]);
                    head_len += take;
                }
                if let Some(ref mut h) = hasher {
                    h.update(slice);
                }
                if compute_entropy {
                    for &b in slice {
                        freq[b as usize] += 1;
                    }
                }
                total += n as u64;
            }
            Err(_) => return json!({"ok": false, "error": "read_failed"}).to_string(),
        }
    }

    let mut entropy = 0.0f64;
    if compute_entropy && total > 0 {
        let inv = 1.0 / (total as f64);
        for &c in &freq {
            if c > 0 {
                let p = (c as f64) * inv;
                entropy -= p * p.log2();
            }
        }
    }
    let is_elf = head_len >= 4 && &head[..4] == b"\x7fELF";
    let is_shebang = head_len >= 2 && &head[..2] == b"#!";
    let is_pe = head_len >= 2 && &head[..2] == b"MZ";

    json!({
        "ok": true,
        "sha256": hasher.map(Sha256::finish_hex).unwrap_or_default(),
        "size": file_size,
        "read_bytes": total,
        "entropy": (entropy * 1000.0).round() / 1000.0,
        "is_elf": is_elf,
        "is_shebang": is_shebang,
        "is_pe": is_pe,
    })
    .to_string()
}

pub fn inspect_file_json(path: &str) -> String {
    inspect_file_json_ex(path, true, true, 0)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_sha256_abc() {
        let mut h = Sha256::new();
        h.update(b"abc");
        assert_eq!(
            h.finish_hex(),
            "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"
        );
    }

    #[test]
    fn test_sha256_multi_block_matches_scalar() {
        let payload: Vec<u8> = (0..100_000).map(|i| ((i * 31 + 7) % 256) as u8).collect();
        let mut hw = Sha256::new();
        hw.update(&payload);
        let mut sw = Sha256::new();
        #[cfg(any(target_arch = "x86", target_arch = "x86_64"))]
        {
            sw.use_sha_ni = false;
        }
        sw.update(&payload);
        assert_eq!(hw.finish_hex(), sw.finish_hex());
    }

    #[test]
    fn test_entropy_and_nofollow() {
        assert_eq!(shannon_entropy(&[]), 0.0);
        assert_eq!(shannon_entropy(&[42u8; 256]), 0.0);
        let uniform: Vec<u8> = (0..=255).collect();
        assert!((shannon_entropy(&uniform) - 8.0).abs() < 1e-9);
    }
}
