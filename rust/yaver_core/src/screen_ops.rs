//! Zero-copy pixel-buffer screen diffing, region clustering, scroll estimation & RGB frame signature diffing.

use serde_json::json;

const CELL: usize = 16;
const PAD: i32 = 12;

type Rect = (i32, i32, i32, i32);

#[inline]
fn meets(a: Rect, b: Rect) -> bool {
    a.0 < b.2 && b.0 < a.2 && a.1 < b.3 && b.1 < a.3
}

#[inline]
fn join(a: Rect, b: Rect) -> Rect {
    (a.0.min(b.0), a.1.min(b.1), a.2.max(b.2), a.3.max(b.3))
}

/// Detect changed bounding boxes between two grayscale frames (`width * height` bytes).
/// Returns JSON: `{"mode":"same"}` | `{"mode":"all"}` | `{"mode":"regions","regions":[[l,t,r,b],...]}`.
pub fn changed_regions_json(
    old: &[u8],
    new: &[u8],
    width: usize,
    height: usize,
    lines_json: &str,
    max_share: f64,
    max_regions: usize,
) -> String {
    let expected = width.saturating_mul(height);
    if width == 0 || height == 0 || old.len() != expected || new.len() != expected {
        return json!({"mode": "all"}).to_string();
    }

    let rows = height.div_ceil(CELL);
    let cols = width.div_ceil(CELL);
    let mut active = vec![false; rows * cols];
    let mut active_count = 0usize;

    for r in 0..rows {
        let y0 = r * CELL;
        let y1 = (y0 + CELL).min(height);
        for c in 0..cols {
            let x0 = c * CELL;
            let x1 = (x0 + CELL).min(width);
            let mut hit = false;
            'cell: for y in y0..y1 {
                let row_off = y * width;
                for x in x0..x1 {
                    let idx = row_off + x;
                    if old[idx].abs_diff(new[idx]) > 12 {
                        hit = true;
                        break 'cell;
                    }
                }
            }
            if hit {
                active[r * cols + c] = true;
                active_count += 1;
            }
        }
    }

    if active_count == 0 {
        return json!({"mode": "same", "regions": []}).to_string();
    }
    if (active_count as f64) > max_share * ((rows * cols) as f64) {
        return json!({"mode": "all"}).to_string();
    }

    let wide = width as i32;
    let high = height as i32;
    let mut regions: Vec<Rect> = Vec::new();
    let mut todo: Vec<(usize, usize)> = Vec::new();

    for sr in 0..rows {
        for sc in 0..cols {
            if !active[sr * cols + sc] {
                continue;
            }
            active[sr * cols + sc] = false;
            todo.push((sr, sc));
            let mut top = sr;
            let mut bottom = sr;
            let mut left = sc;
            let mut right = sc;

            while let Some((r, c)) = todo.pop() {
                top = top.min(r);
                bottom = bottom.max(r);
                left = left.min(c);
                right = right.max(c);

                let r_min = r.saturating_sub(2);
                let r_max = (r + 2).min(rows - 1);
                let c_min = c.saturating_sub(3);
                let c_max = (c + 3).min(cols - 1);
                for nr in r_min..=r_max {
                    for nc in c_min..=c_max {
                        let idx = nr * cols + nc;
                        if active[idx] {
                            active[idx] = false;
                            todo.push((nr, nc));
                        }
                    }
                }
            }

            regions.push((
                (left as i32 * CELL as i32 - PAD).max(0),
                (top as i32 * CELL as i32 - PAD).max(0),
                ((right as i32 + 1) * CELL as i32 + PAD).min(wide),
                ((bottom as i32 + 1) * CELL as i32 + PAD).min(high),
            ));
        }
    }

    let lines: Vec<Rect> = serde_json::from_str::<Vec<[i32; 4]>>(lines_json)
        .unwrap_or_default()
        .into_iter()
        .map(|a| (a[0], a[1], a[2], a[3]))
        .collect();

    let mut grown = true;
    while grown {
        grown = false;
        let mut merged: Vec<Rect> = Vec::with_capacity(regions.len());
        for mut region in regions {
            for &line in &lines {
                if meets(region, line) {
                    let joined = join(region, line);
                    if joined != region {
                        region = joined;
                        grown = true;
                    }
                }
            }
            let mut merged_into_existing = false;
            for other in &mut merged {
                if meets(region, *other) {
                    *other = join(region, *other);
                    grown = true;
                    merged_into_existing = true;
                    break;
                }
            }
            if !merged_into_existing {
                merged.push(region);
            }
        }
        regions = merged;
    }

    for r in &mut regions {
        r.0 = (r.0 - 2).max(0);
        r.1 = (r.1 - 2).max(0);
        r.2 = (r.2 + 2).min(wide);
        r.3 = (r.3 + 2).min(high);
    }

    let area_sum: i64 = regions
        .iter()
        .map(|&(a, b, c, d)| i64::from((c - a).max(0)) * i64::from((d - b).max(0)))
        .sum();
    if regions.len() > max_regions || (area_sum as f64) > max_share * (wide as f64) * (high as f64) {
        return json!({"mode": "all"}).to_string();
    }

    let arr: Vec<[i32; 4]> = regions.into_iter().map(|(a, b, c, d)| [a, b, c, d]).collect();
    json!({"mode": "regions", "regions": arr}).to_string()
}

#[inline]
fn hist_median_int(hist: &[u32; 256], count: usize) -> i32 {
    if count == 0 {
        return 0;
    }
    let mid_hi = count / 2;
    let mid_lo = if count.is_multiple_of(2) { mid_hi - 1 } else { mid_hi };
    let mut acc = 0usize;
    let mut lo_val = 0i32;
    let mut hi_val = 0i32;
    let mut found_lo = false;
    for (v, &c) in hist.iter().enumerate() {
        if c == 0 {
            continue;
        }
        acc += c as usize;
        if !found_lo && acc > mid_lo {
            lo_val = v as i32;
            found_lo = true;
        }
        if acc > mid_hi {
            hi_val = v as i32;
            break;
        }
    }
    (lo_val + hi_val) / 2
}

/// Fast histogram-median region equality check (exact parity with `screen_diff.same_place`).
pub fn same_place(
    old: &[u8],
    new: &[u8],
    width: usize,
    height: usize,
    left: i32,
    top: i32,
    right: i32,
    bottom: i32,
) -> bool {
    let expected = width.saturating_mul(height);
    if width == 0 || height == 0 || old.len() != expected || new.len() != expected {
        return false;
    }
    let l = left.max(0).min(width as i32) as usize;
    let t = top.max(0).min(height as i32) as usize;
    let r = right.max(0).min(width as i32) as usize;
    let b = bottom.max(0).min(height as i32) as usize;
    if l >= r || t >= b {
        return false;
    }

    let area = (r - l) * (b - t);
    let mut hist_a = [0u32; 256];
    let mut hist_b = [0u32; 256];
    for y in t..b {
        let row_off = y * width;
        for x in l..r {
            let idx = row_off + x;
            hist_a[old[idx] as usize] += 1;
            hist_b[new[idx] as usize] += 1;
        }
    }
    let med_a = hist_median_int(&hist_a, area);
    let med_b = hist_median_int(&hist_b, area);

    let mut differs = 0usize;
    let mut ink = 0usize;
    for y in t..b {
        let row_off = y * width;
        for x in l..r {
            let idx = row_off + x;
            let va = old[idx] as i32 - med_a;
            let vb = new[idx] as i32 - med_b;
            if (va - vb).abs() > 32 {
                differs += 1;
            }
            if va.abs() > 24 {
                ink += 1;
            }
        }
    }

    if (ink as f64) < (area as f64) * 0.01 {
        (differs as f64) < (area as f64) * 0.1
    } else {
        (differs as f64) <= (ink as f64) * 0.35
    }
}

/// Vertical scroll offset estimator (exact parity with `screen_diff.scrolled_by`).
pub fn scrolled_by(old: &[u8], new: &[u8], width: usize, height: usize) -> i32 {
    let expected = width.saturating_mul(height);
    if height < 200 || width < 160 || old.len() != expected || new.len() != expected {
        return 0;
    }
    let band_w = width / 32;
    if band_w == 0 {
        return 0;
    }
    let x_start = width / 4;
    let inv_bw = 1.0 / (band_w as f64);

    let mut a = vec![[0.0f64; 16]; height];
    let mut b = vec![[0.0f64; 16]; height];
    for y in 0..height {
        let row_off = y * width + x_start;
        for k in 0..16 {
            let off = row_off + k * band_w;
            let mut sum_a = 0u32;
            let mut sum_b = 0u32;
            for dx in 0..band_w {
                sum_a += old[off + dx] as u32;
                sum_b += new[off + dx] as u32;
            }
            a[y][k] = (sum_a as f64) * inv_bw;
            b[y][k] = (sum_b as f64) * inv_bw;
        }
    }

    let size = 32usize;
    let step = size.max(height / 14);
    let mut votes: Vec<i32> = Vec::new();
    let max_top = height.saturating_sub(2 * size);
    let mut top = size;
    while top < max_top {
        // Compute max std across the 16 columns in b[top..top+size]
        let mut max_std = 0.0f64;
        for k in 0..16 {
            let mut sum = 0.0f64;
            for dy in 0..size {
                sum += b[top + dy][k];
            }
            let mean = sum / (size as f64);
            let mut var_sum = 0.0f64;
            for dy in 0..size {
                let d = b[top + dy][k] - mean;
                var_sum += d * d;
            }
            let std = (var_sum / (size as f64)).sqrt();
            if std > max_std {
                max_std = std;
            }
        }
        if max_std >= 6.0 {
            let mut best_row = 0usize;
            let mut best_err = f64::INFINITY;
            let max_cand = height - size;
            for cand in 0..=max_cand {
                let mut err_sum = 0.0f64;
                for dy in 0..size {
                    let row_a = &a[cand + dy];
                    let row_b = &b[top + dy];
                    for k in 0..16 {
                        err_sum += (row_a[k] - row_b[k]).abs();
                    }
                }
                let mean_err = err_sum / ((size * 16) as f64);
                if mean_err < best_err {
                    best_err = mean_err;
                    best_row = cand;
                }
            }
            if best_err < 1.5 {
                votes.push(top as i32 - best_row as i32);
            }
        }
        top += step;
    }

    let moved: Vec<i32> = votes.iter().copied().filter(|&v| v != 0).collect();
    if moved.is_empty() {
        return 0;
    }
    let mut best_v = moved[0];
    let mut best_cnt = 0usize;
    for &v in &moved {
        let cnt = moved.iter().filter(|&&x| x == v).count();
        if cnt > best_cnt {
            best_cnt = cnt;
            best_v = v;
        }
    }
    let threshold = 2.max(votes.len() / 3);
    if best_cnt >= threshold { best_v } else { 0 }
}

/// Fast RGB signature comparison (exact parity with `actions.screen_watch.different`).
pub fn rgb_different(left: &[u8], right: &[u8]) -> bool {
    if left.is_empty() || left.len() != right.len() {
        return true;
    }
    let mut gt20 = 0usize;
    let mut total_diff = 0u64;
    for (&a, &b) in left.iter().zip(right.iter()) {
        let d = a.abs_diff(b);
        if d > 20 {
            gt20 += 1;
        }
        total_diff += d as u64;
    }
    let n = left.len() as f64;
    ((gt20 as f64) / n) >= 0.008 && ((total_diff as f64) / n) >= 0.3
}

// ---- Fast 2D Real FFT + Integral-Image Zero-Mean Normalized Cross-Correlation ----

#[derive(Clone, Copy, Default)]
#[repr(C)]
struct C32 {
    re: f32,
    im: f32,
}

impl C32 {
    #[inline]
    fn new(re: f32, im: f32) -> Self {
        Self { re, im }
    }
    #[inline]
    fn conj(self) -> Self {
        Self { re: self.re, im: -self.im }
    }
    #[inline]
    fn add(self, o: Self) -> Self {
        Self { re: self.re + o.re, im: self.im + o.im }
    }
    #[inline]
    fn sub(self, o: Self) -> Self {
        Self { re: self.re - o.re, im: self.im - o.im }
    }
    #[inline]
    fn mul(self, o: Self) -> Self {
        Self {
            re: self.re * o.re - self.im * o.im,
            im: self.re * o.im + self.im * o.re,
        }
    }
    #[inline]
    fn mul_conj(self, o: Self) -> Self {
        Self {
            re: self.re * o.re + self.im * o.im,
            im: self.im * o.re - self.re * o.im,
        }
    }
}

#[derive(Clone, Copy, Default)]
#[repr(C, align(16))]
struct C32x4 {
    re: [f32; 4],
    im: [f32; 4],
}

impl C32x4 {
    #[inline(always)]
    fn add(self, o: Self) -> Self {
        Self {
            re: [
                self.re[0] + o.re[0],
                self.re[1] + o.re[1],
                self.re[2] + o.re[2],
                self.re[3] + o.re[3],
            ],
            im: [
                self.im[0] + o.im[0],
                self.im[1] + o.im[1],
                self.im[2] + o.im[2],
                self.im[3] + o.im[3],
            ],
        }
    }

    #[inline(always)]
    fn sub(self, o: Self) -> Self {
        Self {
            re: [
                self.re[0] - o.re[0],
                self.re[1] - o.re[1],
                self.re[2] - o.re[2],
                self.re[3] - o.re[3],
            ],
            im: [
                self.im[0] - o.im[0],
                self.im[1] - o.im[1],
                self.im[2] - o.im[2],
                self.im[3] - o.im[3],
            ],
        }
    }

    #[inline(always)]
    fn scale_mul_c32(self, w: C32) -> Self {
        Self {
            re: [
                self.re[0] * w.re - self.im[0] * w.im,
                self.re[1] * w.re - self.im[1] * w.im,
                self.re[2] * w.re - self.im[2] * w.im,
                self.re[3] * w.re - self.im[3] * w.im,
            ],
            im: [
                self.re[0] * w.im + self.im[0] * w.re,
                self.re[1] * w.im + self.im[1] * w.re,
                self.re[2] * w.im + self.im[2] * w.re,
                self.re[3] * w.im + self.im[3] * w.re,
            ],
        }
    }

    #[inline(always)]
    fn mul_conj(self, o: Self) -> Self {
        Self {
            re: [
                self.re[0] * o.re[0] + self.im[0] * o.im[0],
                self.re[1] * o.re[1] + self.im[1] * o.im[1],
                self.re[2] * o.re[2] + self.im[2] * o.im[2],
                self.re[3] * o.re[3] + self.im[3] * o.im[3],
            ],
            im: [
                self.im[0] * o.re[0] - self.re[0] * o.im[0],
                self.im[1] * o.re[1] - self.re[1] * o.im[1],
                self.im[2] * o.re[2] - self.re[2] * o.im[2],
                self.im[3] * o.re[3] - self.re[3] * o.im[3],
            ],
        }
    }

    #[inline(always)]
    fn scale_f(self, s: f32) -> Self {
        Self {
            re: [self.re[0] * s, self.re[1] * s, self.re[2] * s, self.re[3] * s],
            im: [self.im[0] * s, self.im[1] * s, self.im[2] * s, self.im[3] * s],
        }
    }

    #[inline(always)]
    fn mul_i_sign(self, s_sign: f32) -> Self {
        Self {
            re: [
                -s_sign * self.im[0],
                -s_sign * self.im[1],
                -s_sign * self.im[2],
                -s_sign * self.im[3],
            ],
            im: [
                s_sign * self.re[0],
                s_sign * self.re[1],
                s_sign * self.re[2],
                s_sign * self.re[3],
            ],
        }
    }
}

struct FftPlan1D {
    n: usize,
    stages: Vec<(usize, usize, usize)>, // (r, radix, m)
    tw_fwd: Vec<C32>,
    tw_inv: Vec<C32>,
}

fn factor_2345(mut n: usize) -> Vec<usize> {
    let mut radices = Vec::new();
    while n.is_multiple_of(4) {
        radices.push(4);
        n /= 4;
    }
    while n.is_multiple_of(2) {
        radices.push(2);
        n /= 2;
    }
    while n.is_multiple_of(3) {
        radices.push(3);
        n /= 3;
    }
    while n.is_multiple_of(5) {
        radices.push(5);
        n /= 5;
    }
    debug_assert_eq!(n, 1);
    radices
}

impl FftPlan1D {
    fn new(n: usize) -> Self {
        let radices = factor_2345(n);
        let mut stages = Vec::with_capacity(radices.len());
        let mut r = 1usize;
        for p in radices {
            let m = n / (p * r);
            stages.push((r, p, m));
            r *= p;
        }
        let mut tw_fwd = Vec::with_capacity(n);
        let mut tw_inv = Vec::with_capacity(n);
        let tau = std::f64::consts::TAU;
        for k in 0..n {
            let ang = tau * (k as f64) / (n as f64);
            let (s, c) = ang.sin_cos();
            tw_fwd.push(C32::new(c as f32, -s as f32));
            tw_inv.push(C32::new(c as f32, s as f32));
        }
        Self { n, stages, tw_fwd, tw_inv }
    }

    /// Mixed-radix (2, 3, 4, 5) Stockham auto-sort 1D FFT.
    fn transform(&self, buf: &mut [C32], scratch: &mut [C32], inverse: bool) {
        let n = self.n;
        debug_assert!(buf.len() >= n && scratch.len() >= n);
        let tw = if inverse { &self.tw_inv } else { &self.tw_fwd };
        let s_sign = if inverse { 1.0f32 } else { -1.0f32 };
        let mut src_in_buf = true;

        for &(r, p, m) in &self.stages {
            let (src, dst): (&[C32], &mut [C32]) = if src_in_buf {
                (&buf[..n], &mut scratch[..n])
            } else {
                (&scratch[..n], &mut buf[..n])
            };
            let stride_in = p * m;

            match p {
                2 => {
                    for k in 0..r {
                        let w1 = tw[k * m];
                        let s0 = &src[k * stride_in..k * stride_in + m];
                        let s1 = &src[k * stride_in + m..k * stride_in + 2 * m];
                        for j in 0..m {
                            let a0 = s0[j];
                            let a1 = if r == 1 { s1[j] } else { s1[j].mul(w1) };
                            dst[k * m + j] = a0.add(a1);
                            dst[(k + r) * m + j] = a0.sub(a1);
                        }
                    }
                }
                4 => {
                    for k in 0..r {
                        let km = k * m;
                        let w1 = tw[km];
                        let w2 = tw[2 * km];
                        let w3 = tw[3 * km];
                        let base = k * stride_in;
                        for j in 0..m {
                            let a0 = src[base + j];
                            let (a1, a2, a3) = if r == 1 {
                                (src[base + m + j], src[base + 2 * m + j], src[base + 3 * m + j])
                            } else {
                                (
                                    src[base + m + j].mul(w1),
                                    src[base + 2 * m + j].mul(w2),
                                    src[base + 3 * m + j].mul(w3),
                                )
                            };
                            let t0 = a0.add(a2);
                            let t1 = a0.sub(a2);
                            let t2 = a1.add(a3);
                            let t3 = a1.sub(a3);
                            let t3_i = C32::new(-s_sign * t3.im, s_sign * t3.re);
                            dst[k * m + j] = t0.add(t2);
                            dst[(k + r) * m + j] = t1.add(t3_i);
                            dst[(k + 2 * r) * m + j] = t0.sub(t2);
                            dst[(k + 3 * r) * m + j] = t1.sub(t3_i);
                        }
                    }
                }
                3 => {
                    let s3 = s_sign * 0.8660254037844386f32;
                    for k in 0..r {
                        let km = k * m;
                        let w1 = tw[km];
                        let w2 = tw[2 * km];
                        let base = k * stride_in;
                        for j in 0..m {
                            let a0 = src[base + j];
                            let (a1, a2) = if r == 1 {
                                (src[base + m + j], src[base + 2 * m + j])
                            } else {
                                (src[base + m + j].mul(w1), src[base + 2 * m + j].mul(w2))
                            };
                            let t1 = a1.add(a2);
                            let t2 = C32::new(a0.re - 0.5 * t1.re, a0.im - 0.5 * t1.im);
                            let d = a1.sub(a2);
                            let t3 = C32::new(-s3 * d.im, s3 * d.re);
                            dst[k * m + j] = a0.add(t1);
                            dst[(k + r) * m + j] = t2.add(t3);
                            dst[(k + 2 * r) * m + j] = t2.sub(t3);
                        }
                    }
                }
                5 => {
                    let c1 = 0.3090169943749474f32;
                    let c2 = -0.8090169943749475f32;
                    let s1 = s_sign * 0.9510565162951535f32;
                    let s2 = s_sign * 0.5877852522924731f32;
                    for k in 0..r {
                        let km = k * m;
                        let w1 = tw[km];
                        let w2 = tw[2 * km];
                        let w3 = tw[3 * km];
                        let w4 = tw[4 * km];
                        let base = k * stride_in;
                        for j in 0..m {
                            let a0 = src[base + j];
                            let (a1, a2, a3, a4) = if r == 1 {
                                (
                                    src[base + m + j],
                                    src[base + 2 * m + j],
                                    src[base + 3 * m + j],
                                    src[base + 4 * m + j],
                                )
                            } else {
                                (
                                    src[base + m + j].mul(w1),
                                    src[base + 2 * m + j].mul(w2),
                                    src[base + 3 * m + j].mul(w3),
                                    src[base + 4 * m + j].mul(w4),
                                )
                            };
                            let u1 = a1.add(a4);
                            let u2 = a2.add(a3);
                            let v1 = a1.sub(a4);
                            let v2 = a2.sub(a3);
                            let r1 = C32::new(
                                a0.re + c1 * u1.re + c2 * u2.re,
                                a0.im + c1 * u1.im + c2 * u2.im,
                            );
                            let r2 = C32::new(
                                a0.re + c2 * u1.re + c1 * u2.re,
                                a0.im + c2 * u1.im + c1 * u2.im,
                            );
                            let i1 = C32::new(-(s1 * v1.im + s2 * v2.im), s1 * v1.re + s2 * v2.re);
                            let i2 = C32::new(-(s2 * v1.im - s1 * v2.im), s2 * v1.re - s1 * v2.re);
                            dst[k * m + j] = a0.add(u1).add(u2);
                            dst[(k + r) * m + j] = r1.add(i1);
                            dst[(k + 2 * r) * m + j] = r2.add(i2);
                            dst[(k + 3 * r) * m + j] = r2.sub(i2);
                            dst[(k + 4 * r) * m + j] = r1.sub(i1);
                        }
                    }
                }
                _ => unreachable!(),
            }
            src_in_buf = !src_in_buf;
        }

        if !src_in_buf {
            buf[..n].copy_from_slice(&scratch[..n]);
        }
    }

    /// 4-column batched SoA Stockham auto-sort 1D FFT (auto-vectorizes to SSE2 4-lane ops).
    fn transform_x4(&self, buf: &mut [C32x4], scratch: &mut [C32x4], inverse: bool) {
        let n = self.n;
        debug_assert!(buf.len() >= n && scratch.len() >= n);
        let tw = if inverse { &self.tw_inv } else { &self.tw_fwd };
        let s_sign = if inverse { 1.0f32 } else { -1.0f32 };
        let mut src_in_buf = true;

        for &(r, p, m) in &self.stages {
            let (src, dst): (&[C32x4], &mut [C32x4]) = if src_in_buf {
                (&buf[..n], &mut scratch[..n])
            } else {
                (&scratch[..n], &mut buf[..n])
            };
            let stride_in = p * m;

            match p {
                2 => {
                    for k in 0..r {
                        let w1 = tw[k * m];
                        let s0 = &src[k * stride_in..k * stride_in + m];
                        let s1 = &src[k * stride_in + m..k * stride_in + 2 * m];
                        for j in 0..m {
                            let a0 = s0[j];
                            let a1 = if r == 1 { s1[j] } else { s1[j].scale_mul_c32(w1) };
                            dst[k * m + j] = a0.add(a1);
                            dst[(k + r) * m + j] = a0.sub(a1);
                        }
                    }
                }
                4 => {
                    for k in 0..r {
                        let km = k * m;
                        let w1 = tw[km];
                        let w2 = tw[2 * km];
                        let w3 = tw[3 * km];
                        let base = k * stride_in;
                        for j in 0..m {
                            let a0 = src[base + j];
                            let (a1, a2, a3) = if r == 1 {
                                (src[base + m + j], src[base + 2 * m + j], src[base + 3 * m + j])
                            } else {
                                (
                                    src[base + m + j].scale_mul_c32(w1),
                                    src[base + 2 * m + j].scale_mul_c32(w2),
                                    src[base + 3 * m + j].scale_mul_c32(w3),
                                )
                            };
                            let t0 = a0.add(a2);
                            let t1 = a0.sub(a2);
                            let t2 = a1.add(a3);
                            let t3_i = a1.sub(a3).mul_i_sign(s_sign);
                            dst[k * m + j] = t0.add(t2);
                            dst[(k + r) * m + j] = t1.add(t3_i);
                            dst[(k + 2 * r) * m + j] = t0.sub(t2);
                            dst[(k + 3 * r) * m + j] = t1.sub(t3_i);
                        }
                    }
                }
                3 => {
                    let s3 = s_sign * 0.8660254037844386f32;
                    for k in 0..r {
                        let km = k * m;
                        let w1 = tw[km];
                        let w2 = tw[2 * km];
                        let base = k * stride_in;
                        for j in 0..m {
                            let a0 = src[base + j];
                            let (a1, a2) = if r == 1 {
                                (src[base + m + j], src[base + 2 * m + j])
                            } else {
                                (
                                    src[base + m + j].scale_mul_c32(w1),
                                    src[base + 2 * m + j].scale_mul_c32(w2),
                                )
                            };
                            let t1 = a1.add(a2);
                            let t2 = a0.sub(t1.scale_f(0.5));
                            let t3 = a1.sub(a2).mul_i_sign(s3);
                            dst[k * m + j] = a0.add(t1);
                            dst[(k + r) * m + j] = t2.add(t3);
                            dst[(k + 2 * r) * m + j] = t2.sub(t3);
                        }
                    }
                }
                5 => {
                    let c1 = 0.3090169943749474f32;
                    let c2 = -0.8090169943749475f32;
                    let s1 = s_sign * 0.9510565162951535f32;
                    let s2 = s_sign * 0.5877852522924731f32;
                    for k in 0..r {
                        let km = k * m;
                        let w1 = tw[km];
                        let w2 = tw[2 * km];
                        let w3 = tw[3 * km];
                        let w4 = tw[4 * km];
                        let base = k * stride_in;
                        for j in 0..m {
                            let a0 = src[base + j];
                            let (a1, a2, a3, a4) = if r == 1 {
                                (
                                    src[base + m + j],
                                    src[base + 2 * m + j],
                                    src[base + 3 * m + j],
                                    src[base + 4 * m + j],
                                )
                            } else {
                                (
                                    src[base + m + j].scale_mul_c32(w1),
                                    src[base + 2 * m + j].scale_mul_c32(w2),
                                    src[base + 3 * m + j].scale_mul_c32(w3),
                                    src[base + 4 * m + j].scale_mul_c32(w4),
                                )
                            };
                            let u1 = a1.add(a4);
                            let u2 = a2.add(a3);
                            let v1 = a1.sub(a4);
                            let v2 = a2.sub(a3);
                            let r1 = a0.add(u1.scale_f(c1)).add(u2.scale_f(c2));
                            let r2 = a0.add(u1.scale_f(c2)).add(u2.scale_f(c1));
                            let i1 = v1.scale_f(s1).add(v2.scale_f(s2)).mul_i_sign(1.0);
                            let i2 = v1.scale_f(s2).sub(v2.scale_f(s1)).mul_i_sign(1.0);
                            dst[k * m + j] = a0.add(u1).add(u2);
                            dst[(k + r) * m + j] = r1.add(i1);
                            dst[(k + 2 * r) * m + j] = r2.add(i2);
                            dst[(k + 3 * r) * m + j] = r2.sub(i2);
                            dst[(k + 4 * r) * m + j] = r1.sub(i1);
                        }
                    }
                }
                _ => unreachable!(),
            }
            src_in_buf = !src_in_buf;
        }

        if !src_in_buf {
            buf[..n].copy_from_slice(&scratch[..n]);
        }
    }
}

#[inline]
fn smooth_235_even(v: usize) -> usize {
    let mut cur = v.max(16);
    if !cur.is_multiple_of(2) {
        cur += 1;
    }
    loop {
        let mut x = cur;
        for p in [2usize, 3, 5] {
            while x.is_multiple_of(p) {
                x /= p;
            }
        }
        if x == 1 {
            return cur;
        }
        cur += 2;
    }
}

/// Forward row-wise real-to-half-complex FFT for `rows` nonzero rows of width `cols` into `out_rows` (`rows x half_w`).
fn rfft_rows_into(
    data: &[f32],
    rows: usize,
    cols: usize,
    nw: usize,
    fft_w: &FftPlan1D,
    out_rows: &mut [C32],
    row_buf: &mut [C32],
    row_scr: &mut [C32],
) {
    let half_w = nw / 2 + 1;
    let mut r = 0usize;
    while r + 1 < rows {
        let r0 = &data[r * cols..(r + 1) * cols];
        let r1 = &data[(r + 1) * cols..(r + 2) * cols];
        for x in 0..cols {
            row_buf[x] = C32::new(r0[x], r1[x]);
        }
        row_buf[cols..nw].fill(C32::default());
        fft_w.transform(row_buf, row_scr, false);

        let dst0 = r * half_w;
        let dst1 = (r + 1) * half_w;
        out_rows[dst0] = C32::new(row_buf[0].re, 0.0);
        out_rows[dst1] = C32::new(row_buf[0].im, 0.0);
        out_rows[dst0 + nw / 2] = C32::new(row_buf[nw / 2].re, 0.0);
        out_rows[dst1 + nw / 2] = C32::new(row_buf[nw / 2].im, 0.0);
        for kx in 1..nw / 2 {
            let a = row_buf[kx];
            let b = row_buf[nw - kx].conj();
            out_rows[dst0 + kx] = C32::new(0.5 * (a.re + b.re), 0.5 * (a.im + b.im));
            out_rows[dst1 + kx] = C32::new(0.5 * (a.im - b.im), -0.5 * (a.re - b.re));
        }
        r += 2;
    }
    if r < rows {
        let r0 = &data[r * cols..(r + 1) * cols];
        for x in 0..cols {
            row_buf[x] = C32::new(r0[x], 0.0);
        }
        row_buf[cols..nw].fill(C32::default());
        fft_w.transform(row_buf, row_scr, false);
        let dst0 = r * half_w;
        out_rows[dst0..dst0 + half_w].copy_from_slice(&row_buf[..half_w]);
    }
}

/// Cache-blocked 16x16 transpose from `src` (`src_rows x half_w`) into `dst` (`half_w x nh`), zeroing `src_rows..nh`.
fn transpose_rows_to_cols_padded(
    src: &[C32],
    src_rows: usize,
    half_w: usize,
    nh: usize,
    dst: &mut [C32],
) {
    const B: usize = 16;
    for kx in 0..half_w {
        dst[kx * nh + src_rows..(kx + 1) * nh].fill(C32::default());
    }
    let mut y0 = 0usize;
    while y0 < src_rows {
        let y1 = (y0 + B).min(src_rows);
        let mut x0 = 0usize;
        while x0 < half_w {
            let x1 = (x0 + B).min(half_w);
            for y in y0..y1 {
                let s_off = y * half_w;
                for kx in x0..x1 {
                    dst[kx * nh + y] = src[s_off + kx];
                }
            }
            x0 += B;
        }
        y0 += B;
    }
}

/// Cache-blocked 16x16 transpose from `src` (`half_w x nh`, only rows `0..out_h`) into `dst` (`out_h x half_w`).
fn transpose_cols_to_rows_crop(
    src: &[C32],
    half_w: usize,
    nh: usize,
    out_h: usize,
    dst: &mut [C32],
) {
    const B: usize = 16;
    let mut x0 = 0usize;
    while x0 < half_w {
        let x1 = (x0 + B).min(half_w);
        let mut y0 = 0usize;
        while y0 < out_h {
            let y1 = (y0 + B).min(out_h);
            for kx in x0..x1 {
                let s_off = kx * nh;
                for y in y0..y1 {
                    dst[y * half_w + kx] = src[s_off + y];
                }
            }
            y0 += B;
        }
        x0 += B;
    }
}

/// Inverse row-wise half-complex-to-real FFT from `in_rows` (`out_h x half_w`) into `out_real` (`out_h x out_w`).
fn irfft_rows_crop(
    in_rows: &[C32],
    nh: usize,
    nw: usize,
    out_h: usize,
    out_w: usize,
    fft_w: &FftPlan1D,
    out_real: &mut [f32],
    row_buf: &mut [C32],
    row_scr: &mut [C32],
) {
    let half_w = nw / 2 + 1;
    let inv_scale = 1.0f32 / ((nh * nw) as f32);
    let mut y = 0usize;
    while y + 1 < out_h {
        let g0 = &in_rows[y * half_w..(y + 1) * half_w];
        let g1 = &in_rows[(y + 1) * half_w..(y + 2) * half_w];
        row_buf[0] = C32::new(g0[0].re, g1[0].re);
        row_buf[nw / 2] = C32::new(g0[nw / 2].re, g1[nw / 2].re);
        for kx in 1..nw / 2 {
            let a = g0[kx];
            let b = g1[kx];
            row_buf[kx] = C32::new(a.re - b.im, a.im + b.re);
            row_buf[nw - kx] = C32::new(a.re + b.im, -a.im + b.re);
        }
        fft_w.transform(row_buf, row_scr, true);
        let (d0, d1_rest) = out_real[y * out_w..(y + 2) * out_w].split_at_mut(out_w);
        let d1 = &mut d1_rest[..out_w];
        for x in 0..out_w {
            d0[x] = row_buf[x].re * inv_scale;
            d1[x] = row_buf[x].im * inv_scale;
        }
        y += 2;
    }
    if y < out_h {
        let g0 = &in_rows[y * half_w..(y + 1) * half_w];
        row_buf[0] = C32::new(g0[0].re, 0.0);
        row_buf[nw / 2] = C32::new(g0[nw / 2].re, 0.0);
        for kx in 1..nw / 2 {
            let a = g0[kx];
            row_buf[kx] = a;
            row_buf[nw - kx] = a.conj();
        }
        fft_w.transform(row_buf, row_scr, true);
        let d0 = &mut out_real[y * out_w..(y + 1) * out_w];
        for x in 0..out_w {
            d0[x] = row_buf[x].re * inv_scale;
        }
    }
}

fn build_integrals(pixels32: &[f32], w: usize, h: usize) -> (Vec<f64>, Vec<f64>) {
    let sw = w + 1;
    let mut sums = vec![0.0f64; (h + 1) * sw];
    let mut squares = vec![0.0f64; (h + 1) * sw];
    for y in 0..h {
        let mut row_s = 0.0f64;
        let mut row_q = 0.0f64;
        let p_row = &pixels32[y * w..(y + 1) * w];
        let prev_off = y * sw;
        let cur_off = (y + 1) * sw;
        for x in 0..w {
            let v = p_row[x] as f64;
            row_s += v;
            row_q += v * v;
            sums[cur_off + x + 1] = sums[prev_off + x + 1] + row_s;
            squares[cur_off + x + 1] = squares[prev_off + x + 1] + row_q;
        }
    }
    (sums, squares)
}

#[inline]
fn box_val(tbl: &[f64], sw: usize, y: usize, x: usize, th: usize, tw: usize) -> f64 {
    let y0 = y * sw;
    let y1 = (y + th) * sw;
    tbl[y1 + x + tw] - tbl[y0 + x + tw] - tbl[y1 + x] + tbl[y0 + x]
}

fn prepare_part(part: &[f32], tw: usize, th: usize) -> Option<(Vec<f32>, f64)> {
    if part.iter().any(|v| !v.is_finite()) {
        return None;
    }
    let area = tw.checked_mul(th)?;
    if area == 0 || part.len() != area {
        return None;
    }
    let sum: f64 = part.iter().map(|&v| v as f64).sum();
    let mean = (sum / (area as f64)) as f32;
    let mut part_zero = Vec::with_capacity(area);
    let mut ss = 0.0f64;
    for &v in part {
        let z = v - mean;
        part_zero.push(z);
        let zd = z as f64;
        ss += zd * zd;
    }
    Some((part_zero, ss))
}

fn score_best_from_corr(
    corr: &[f32],
    sums: &[f64],
    squares: &[f64],
    hay_w: usize,
    out_w: usize,
    out_h: usize,
    tw: usize,
    th: usize,
    part_ss: f64,
) -> (f64, i32, i32) {
    let sw = hay_w + 1;
    let area_f = (tw * th) as f64;
    let inv_area = 1.0f64 / area_f;
    let mut best_ratio_sq = 0.0f64;
    let mut best_pos_found = false;
    let mut best_neg_score = f64::NEG_INFINITY;
    let mut best_x = 0i32;
    let mut best_y = 0i32;

    for y in 0..out_h {
        let c_row = &corr[y * out_w..(y + 1) * out_w];
        for (x, &c_val) in c_row.iter().enumerate() {
            let c = c_val as f64;
            let bsum = box_val(sums, sw, y, x, th, tw);
            let bsq = box_val(squares, sw, y, x, th, tw);
            let win_var = (bsq - (bsum * bsum) * inv_area).max(area_f);
            if c > 0.0 {
                let r_sq = (c * c) / win_var;
                if r_sq.is_finite() && (!best_pos_found || r_sq > best_ratio_sq) {
                    best_pos_found = true;
                    best_ratio_sq = r_sq;
                    best_x = x as i32;
                    best_y = y as i32;
                }
            } else if !best_pos_found {
                let spread = (win_var * part_ss).sqrt();
                if spread > 0.0 && spread.is_finite() {
                    let s = c / spread;
                    if s.is_finite() && s > best_neg_score {
                        best_neg_score = s;
                        best_x = x as i32;
                        best_y = y as i32;
                    }
                }
            }
        }
    }
    if best_pos_found {
        ((best_ratio_sq / part_ss).sqrt(), best_x, best_y)
    } else if best_neg_score.is_finite() {
        (best_neg_score, best_x, best_y)
    } else {
        (0.0, 0, 0)
    }
}

fn pack_rows_to_x4_group(
    src_rows: &[C32],
    src_rows_h: usize,
    half_w: usize,
    kx0: usize,
    nh: usize,
    dst_x4: &mut [C32x4],
) {
    let rem = (half_w - kx0).min(4);
    if rem == 4 {
        for y in 0..src_rows_h {
            let row = &src_rows[y * half_w + kx0..y * half_w + kx0 + 4];
            dst_x4[y] = C32x4 {
                re: [row[0].re, row[1].re, row[2].re, row[3].re],
                im: [row[0].im, row[1].im, row[2].im, row[3].im],
            };
        }
    } else {
        for y in 0..src_rows_h {
            let off = y * half_w + kx0;
            let mut re = [0.0f32; 4];
            let mut im = [0.0f32; 4];
            for l in 0..rem {
                re[l] = src_rows[off + l].re;
                im[l] = src_rows[off + l].im;
            }
            dst_x4[y] = C32x4 { re, im };
        }
    }
    dst_x4[src_rows_h..nh].fill(C32x4::default());
}

fn unpack_x4_group_to_rows(
    src_x4: &[C32x4],
    out_h: usize,
    half_w: usize,
    kx0: usize,
    dst_rows: &mut [C32],
) {
    let rem = (half_w - kx0).min(4);
    if rem == 4 {
        for y in 0..out_h {
            let v = src_x4[y];
            let dst = &mut dst_rows[y * half_w + kx0..y * half_w + kx0 + 4];
            dst[0] = C32::new(v.re[0], v.im[0]);
            dst[1] = C32::new(v.re[1], v.im[1]);
            dst[2] = C32::new(v.re[2], v.im[2]);
            dst[3] = C32::new(v.re[3], v.im[3]);
        }
    } else {
        for y in 0..out_h {
            let v = src_x4[y];
            let off = y * half_w + kx0;
            for l in 0..rem {
                dst_rows[off + l] = C32::new(v.re[l], v.im[l]);
            }
        }
    }
}

struct PatchAreaWork {
    rows_tmp: Vec<C32>,
    col4_buf: Vec<C32x4>,
    col4_scr: Vec<C32x4>,
    corr: Vec<f32>,
    row_buf: Vec<C32>,
    row_scr: Vec<C32>,
}

impl PatchAreaWork {
    fn new(w: usize, h: usize, nh: usize, nw: usize) -> Self {
        let half_w = nw / 2 + 1;
        Self {
            rows_tmp: vec![C32::default(); h.max(nh) * half_w],
            col4_buf: vec![C32x4::default(); nh],
            col4_scr: vec![C32x4::default(); nh],
            corr: vec![0.0f32; w * h],
            row_buf: vec![C32::default(); nw],
            row_scr: vec![C32::default(); nw],
        }
    }
}

pub struct PatchArea {
    w: usize,
    h: usize,
    nh: usize,
    nw: usize,
    fft_h: FftPlan1D,
    fft_w: FftPlan1D,
    spec_t4: Vec<C32x4>,
    sums: Vec<f64>,
    squares: Vec<f64>,
    work: std::sync::Mutex<PatchAreaWork>,
}

impl PatchArea {
    pub fn new(hay: &[f32], w: usize, h: usize) -> Option<Self> {
        let area = w.checked_mul(h)?;
        if w == 0 || h == 0 || hay.len() != area || hay.iter().any(|v| !v.is_finite()) {
            return None;
        }
        let sum: f64 = hay.iter().map(|&v| v as f64).sum();
        let mean = (sum / (area as f64)) as f32;
        let pixels32: Vec<f32> = hay.iter().map(|&v| v - mean).collect();
        let (sums, squares) = build_integrals(&pixels32, w, h);

        let nh = smooth_235_even(2 * h);
        let nw = smooth_235_even(2 * w);
        let fft_h = FftPlan1D::new(nh);
        let fft_w = FftPlan1D::new(nw);
        let half_w = nw / 2 + 1;
        let groups = half_w.div_ceil(4);

        let mut rows_tmp = vec![C32::default(); h.max(nh) * half_w];
        let mut spec_t4 = vec![C32x4::default(); groups * nh];
        let mut row_buf = vec![C32::default(); nw];
        let mut row_scr = vec![C32::default(); nw];
        let mut col4_scr = vec![C32x4::default(); nh];

        rfft_rows_into(&pixels32, h, w, nw, &fft_w, &mut rows_tmp, &mut row_buf, &mut row_scr);
        for g in 0..groups {
            let off = g * nh;
            let grp = &mut spec_t4[off..off + nh];
            pack_rows_to_x4_group(&rows_tmp, h, half_w, g * 4, nh, grp);
            fft_h.transform_x4(grp, &mut col4_scr, false);
        }

        let work = PatchAreaWork {
            rows_tmp,
            col4_buf: vec![C32x4::default(); nh],
            col4_scr,
            corr: vec![0.0f32; area],
            row_buf,
            row_scr,
        };

        Some(Self {
            w,
            h,
            nh,
            nw,
            fft_h,
            fft_w,
            spec_t4,
            sums,
            squares,
            work: std::sync::Mutex::new(work),
        })
    }

    fn best_with_work(
        &self,
        part: &[f32],
        tw: usize,
        th: usize,
        work: &mut PatchAreaWork,
    ) -> Option<(f64, i32, i32)> {
        if tw == 0 || th == 0 || part.len() != tw.checked_mul(th)? {
            return None;
        }
        if part.iter().any(|v| !v.is_finite()) {
            return None;
        }
        if th > self.h || tw > self.w {
            return Some((0.0, 0, 0));
        }
        let (part_zero, part_ss) = prepare_part(part, tw, th)?;
        let part_area = (tw * th) as f64;
        if part_ss / part_area < 4.0 {
            return Some((0.0, 0, 0));
        }

        let out_h = self.h - th + 1;
        let out_w = self.w - tw + 1;
        let half_w = self.nw / 2 + 1;
        let groups = half_w.div_ceil(4);

        rfft_rows_into(
            &part_zero,
            th,
            tw,
            self.nw,
            &self.fft_w,
            &mut work.rows_tmp,
            &mut work.row_buf,
            &mut work.row_scr,
        );

        for g in 0..groups {
            let kx0 = g * 4;
            pack_rows_to_x4_group(&work.rows_tmp, th, half_w, kx0, self.nh, &mut work.col4_buf);
            self.fft_h.transform_x4(&mut work.col4_buf, &mut work.col4_scr, false);
            let hay_col = &self.spec_t4[g * self.nh..(g + 1) * self.nh];
            for y in 0..self.nh {
                work.col4_buf[y] = hay_col[y].mul_conj(work.col4_buf[y]);
            }
            self.fft_h.transform_x4(&mut work.col4_buf, &mut work.col4_scr, true);
            unpack_x4_group_to_rows(&work.col4_buf, out_h, half_w, kx0, &mut work.rows_tmp);
        }

        irfft_rows_crop(
            &work.rows_tmp,
            self.nh,
            self.nw,
            out_h,
            out_w,
            &self.fft_w,
            &mut work.corr,
            &mut work.row_buf,
            &mut work.row_scr,
        );

        Some(score_best_from_corr(
            &work.corr,
            &self.sums,
            &self.squares,
            self.w,
            out_w,
            out_h,
            tw,
            th,
            part_ss,
        ))
    }

    pub fn best(&self, part: &[f32], tw: usize, th: usize) -> Option<(f64, i32, i32)> {
        let mut guard = self.work.lock().ok()?;
        self.best_with_work(part, tw, th, &mut guard)
    }

    pub fn best_batch(&self, parts: &[(&[f32], usize, usize)]) -> Vec<Option<(f64, i32, i32)>> {
        let count = parts.len();
        if count == 0 {
            return Vec::new();
        }
        if count == 1 {
            let (p, tw, th) = parts[0];
            return vec![self.best(p, tw, th)];
        }
        let n_threads = std::thread::available_parallelism()
            .map(|n| n.get())
            .unwrap_or(1)
            .clamp(1, 4)
            .min(count);
        if n_threads <= 1 {
            let Ok(mut guard) = self.work.lock() else {
                return vec![None; count];
            };
            return parts
                .iter()
                .map(|&(p, tw, th)| self.best_with_work(p, tw, th, &mut guard))
                .collect();
        }

        let next_idx = std::sync::atomic::AtomicUsize::new(0);
        let results: Vec<std::sync::Mutex<Option<(f64, i32, i32)>>> =
            (0..count).map(|_| std::sync::Mutex::new(None)).collect();

        std::thread::scope(|scope| {
            for _ in 0..n_threads {
                scope.spawn(|| {
                    let mut work = PatchAreaWork::new(self.w, self.h, self.nh, self.nw);
                    loop {
                        let i = next_idx.fetch_add(1, std::sync::atomic::Ordering::Relaxed);
                        if i >= count {
                            break;
                        }
                        let (p, tw, th) = parts[i];
                        let res = self.best_with_work(p, tw, th, &mut work);
                        if let Ok(mut slot) = results[i].lock() {
                            *slot = res;
                        }
                    }
                });
            }
        });

        results
            .into_iter()
            .map(|m| m.into_inner().ok().flatten())
            .collect()
    }
}

/// One-shot sliding zero-mean normalized cross-correlation (ZNCC) patch search.
/// Uses direct spatial dot product for small search workloads and 2D real FFT for larger ones.
pub fn find_patch(
    hay: &[f32],
    hay_w: usize,
    hay_h: usize,
    part: &[f32],
    part_w: usize,
    part_h: usize,
) -> Option<(f64, i32, i32)> {
    let hay_area = hay_w.checked_mul(hay_h)?;
    let part_area = part_w.checked_mul(part_h)?;
    if hay_w == 0 || hay_h == 0 || part_w == 0 || part_h == 0 {
        return None;
    }
    if hay.len() != hay_area || part.len() != part_area {
        return None;
    }
    if hay.iter().any(|v| !v.is_finite()) || part.iter().any(|v| !v.is_finite()) {
        return None;
    }
    if part_h > hay_h || part_w > hay_w {
        return Some((0.0, 0, 0));
    }

    let (part_zero, part_ss) = prepare_part(part, part_w, part_h)?;
    if part_ss / (part_area as f64) < 4.0 {
        return Some((0.0, 0, 0));
    }

    let hay_sum: f64 = hay.iter().map(|&v| v as f64).sum();
    let hay_mean = (hay_sum / (hay_area as f64)) as f32;
    let pixels32: Vec<f32> = hay.iter().map(|&v| v - hay_mean).collect();
    let (sums, squares) = build_integrals(&pixels32, hay_w, hay_h);

    let out_h = hay_h - part_h + 1;
    let out_w = hay_w - part_w + 1;
    let spatial_ops = out_h.saturating_mul(out_w).saturating_mul(part_area);

    if spatial_ops <= 2_500_000 {
        let mut corr = vec![0.0f32; out_h * out_w];
        for y in 0..out_h {
            for x in 0..out_w {
                let mut acc = 0.0f32;
                for dy in 0..part_h {
                    let h_row = &pixels32[(y + dy) * hay_w + x..(y + dy) * hay_w + x + part_w];
                    let p_row = &part_zero[dy * part_w..(dy + 1) * part_w];
                    for dx in 0..part_w {
                        acc += h_row[dx] * p_row[dx];
                    }
                }
                corr[y * out_w + x] = acc;
            }
        }
        return Some(score_best_from_corr(
            &corr,
            &sums,
            &squares,
            hay_w,
            out_w,
            out_h,
            part_w,
            part_h,
            part_ss,
        ));
    }

    let nh = smooth_235_even(hay_h + part_h - 1);
    let nw = smooth_235_even(hay_w + part_w - 1);
    let fft_h = FftPlan1D::new(nh);
    let fft_w = FftPlan1D::new(nw);
    let half_w = nw / 2 + 1;
    let spec_len = nh * half_w;

    let mut rows_tmp = vec![C32::default(); hay_h.max(out_h) * half_w];
    let mut hay_cols = vec![C32::default(); spec_len];
    let mut part_cols = vec![C32::default(); spec_len];
    let mut row_buf = vec![C32::default(); nw];
    let mut row_scr = vec![C32::default(); nw];
    let mut col_scr = vec![C32::default(); nh];

    rfft_rows_into(&pixels32, hay_h, hay_w, nw, &fft_w, &mut rows_tmp, &mut row_buf, &mut row_scr);
    transpose_rows_to_cols_padded(&rows_tmp, hay_h, half_w, nh, &mut hay_cols);

    rfft_rows_into(&part_zero, part_h, part_w, nw, &fft_w, &mut rows_tmp, &mut row_buf, &mut row_scr);
    transpose_rows_to_cols_padded(&rows_tmp, part_h, half_w, nh, &mut part_cols);

    for kx in 0..half_w {
        let off = kx * nh;
        let hc = &mut hay_cols[off..off + nh];
        let pc = &mut part_cols[off..off + nh];
        fft_h.transform(hc, &mut col_scr, false);
        fft_h.transform(pc, &mut col_scr, false);
        for y in 0..nh {
            pc[y] = hc[y].mul_conj(pc[y]);
        }
        fft_h.transform(pc, &mut col_scr, true);
    }

    transpose_cols_to_rows_crop(&part_cols, half_w, nh, out_h, &mut rows_tmp);
    let mut corr = vec![0.0f32; out_h * out_w];
    irfft_rows_crop(
        &rows_tmp,
        nh,
        nw,
        out_h,
        out_w,
        &fft_w,
        &mut corr,
        &mut row_buf,
        &mut row_scr,
    );
    Some(score_best_from_corr(
        &corr,
        &sums,
        &squares,
        hay_w,
        out_w,
        out_h,
        part_w,
        part_h,
        part_ss,
    ))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_changed_regions_and_same_place() {
        let w = 320usize;
        let h = 240usize;
        let base = vec![245u8; w * h];
        let mut changed = base.clone();
        for y in 40..70 {
            for x in 50..110 {
                changed[y * w + x] = 10;
            }
        }
        let same_res: serde_json::Value =
            serde_json::from_str(&changed_regions_json(&base, &base, w, h, "[]", 0.45, 6)).unwrap();
        assert_eq!(same_res["mode"], "same");

        let diff_res: serde_json::Value =
            serde_json::from_str(&changed_regions_json(&base, &changed, w, h, "[[45,45,95,65]]", 0.45, 6)).unwrap();
        assert_eq!(diff_res["mode"], "regions");
        assert_eq!(diff_res["regions"].as_array().unwrap().len(), 1);

        assert!(same_place(&base, &changed, w, h, 150, 100, 250, 180));
        assert!(!same_place(&base, &changed, w, h, 40, 35, 115, 75));
    }

    #[test]
    fn test_scrolled_by_and_rgb_diff() {
        let w = 320usize;
        let h = 240usize;
        let mut base = vec![245u8; w * h];
        for y in (20..210).step_by(24) {
            for dy in 0..10 {
                for x in 30..270 {
                    base[(y + dy) * w + x] = ((x * 7 + y) % 60 + 20) as u8;
                }
            }
        }
        let mut scrolled = vec![245u8; w * h];
        scrolled[24 * w..].copy_from_slice(&base[..(h - 24) * w]);
        assert_eq!(scrolled_by(&base, &scrolled, w, h), 24);

        let left = vec![100u8; 15552];
        let mut right = left.clone();
        assert!(!rgb_different(&left, &right));
        for b in &mut right[..500] {
            *b = 200;
        }
        assert!(rgb_different(&left, &right));
    }

    #[test]
    fn test_find_patch_and_patch_area_spatial_and_fft_parity() {
        // Odd dimensions covering both spatial path (small) and FFT path (larger)
        let hay_w = 211usize;
        let hay_h = 183usize;
        let mut hay = vec![0.0f32; hay_w * hay_h];
        let mut state: u64 = 0x9e37_79b9_7f4a_7c15;
        for v in &mut hay {
            state = state.wrapping_mul(6364136223846793005).wrapping_add(1442695040888963407);
            *v = ((state >> 40) % 240) as f32;
        }
        // Extract odd-sized patch from (79, 63) of size 47x53 (spatial_ops > 2.5M -> FFT path)
        let (px, py, pw, ph) = (79usize, 63usize, 47usize, 53usize);
        let mut part = vec![0.0f32; pw * ph];
        for dy in 0..ph {
            for dx in 0..pw {
                part[dy * pw + dx] = hay[(py + dy) * hay_w + (px + dx)];
            }
        }

        let (sc_fft, fx, fy) = find_patch(&hay, hay_w, hay_h, &part, pw, ph).unwrap();
        assert!(sc_fft > 0.9999, "expected ~1.0 score, got {sc_fft}");
        assert_eq!((fx, fy), (px as i32, py as i32));

        let area = PatchArea::new(&hay, hay_w, hay_h).unwrap();
        let (sc_area, ax, ay) = area.best(&part, pw, ph).unwrap();
        assert!(sc_area > 0.9999, "expected ~1.0 area score, got {sc_area}");
        assert_eq!((ax, ay), (px as i32, py as i32));

        // Small patch triggering direct spatial path (spatial_ops <= 2.5M)
        let (sx, sy, sw, sh) = (17usize, 19usize, 11usize, 13usize);
        let mut small_part = vec![0.0f32; sw * sh];
        for dy in 0..sh {
            for dx in 0..sw {
                small_part[dy * sw + dx] = hay[(sy + dy) * hay_w + (sx + dx)];
            }
        }
        let (sc_sp, rx, ry) = find_patch(&hay, hay_w, hay_h, &small_part, sw, sh).unwrap();
        assert!(sc_sp > 0.9999);
        assert_eq!((rx, ry), (sx as i32, sy as i32));
        let (sc_area_sp, arx, ary) = area.best(&small_part, sw, sh).unwrap();
        assert!(sc_area_sp > 0.9999);
        assert_eq!((arx, ary), (sx as i32, sy as i32));
        assert!((sc_sp - sc_area_sp).abs() < 1e-4);

        let batch = area.best_batch(&[(&part, pw, ph), (&small_part, sw, sh)]);
        assert_eq!(batch.len(), 2);
        assert_eq!(batch[0].unwrap().1, px as i32);
        assert_eq!(batch[0].unwrap().2, py as i32);
        assert_eq!(batch[1].unwrap().1, sx as i32);
        assert_eq!(batch[1].unwrap().2, sy as i32);
    }

    #[test]
    fn test_find_patch_edge_cases_and_guards() {
        let hay = vec![50.0f32; 40 * 30];
        let flat_part = vec![10.0f32; 12 * 10];
        // Zero-variance part returns (0.0, 0, 0)
        assert_eq!(find_patch(&hay, 40, 30, &flat_part, 12, 10), Some((0.0, 0, 0)));
        let area = PatchArea::new(&hay, 40, 30).unwrap();
        assert_eq!(area.best(&flat_part, 12, 10), Some((0.0, 0, 0)));

        // Oversized part returns (0.0, 0, 0)
        let mut big_part = vec![0.0f32; 45 * 10];
        for (i, v) in big_part.iter_mut().enumerate() {
            *v = (i % 100) as f32;
        }
        assert_eq!(find_patch(&hay, 40, 30, &big_part, 45, 10), Some((0.0, 0, 0)));
        assert_eq!(area.best(&big_part, 45, 10), Some((0.0, 0, 0)));

        // NaN / Inf guard
        let mut nan_hay = hay.clone();
        nan_hay[5] = f32::NAN;
        assert!(find_patch(&nan_hay, 40, 30, &flat_part, 12, 10).is_none());
        assert!(PatchArea::new(&nan_hay, 40, 30).is_none());

        let mut nan_part = vec![0.0f32; 12 * 10];
        for (i, v) in nan_part.iter_mut().enumerate() {
            *v = (i * 5) as f32;
        }
        nan_part[3] = f32::INFINITY;
        assert!(find_patch(&hay, 40, 30, &nan_part, 12, 10).is_none());
        assert!(area.best(&nan_part, 12, 10).is_none());

        // Length mismatch / zero dimension guard
        assert!(find_patch(&hay, 41, 30, &flat_part, 12, 10).is_none());
        assert!(find_patch(&hay, 0, 30, &flat_part, 12, 10).is_none());
        assert!(find_patch(&hay, 40, 30, &flat_part, 0, 10).is_none());
    }
}
