//! Yaver Linux native Rust core (`libyaver_core.so`).
//!
//! Provides memory-safe, zero-subprocess, C-ABI bindings consumed by Python via `ctypes`
//! with automatic fallback to pure Python when unavailable.

pub mod audit_ring;
pub mod file_find;
pub mod file_scan;
pub mod path_guard;
pub mod proc_scan;
pub mod screen_ops;
pub mod sensitive;
pub mod ssrf;
pub mod text_guard;
pub mod turkish_nlp;
pub mod typo;

use std::ffi::CString;
use std::os::raw::c_char;
use std::slice;

const VERSION_C: &[u8] = b"0.4.1-rust\0";

#[inline]
pub(crate) fn bytes_from_raw<'a>(ptr: *const u8, len: usize) -> &'a [u8] {
    if ptr.is_null() || len == 0 {
        return &[];
    }
    unsafe { slice::from_raw_parts(ptr, len) }
}

pub(crate) fn str_from_raw<'a>(ptr: *const u8, len: usize) -> &'a str {
    let bytes = bytes_from_raw(ptr, len);
    if bytes.is_empty() {
        return "";
    }
    std::str::from_utf8(bytes).unwrap_or("")
}

pub(crate) fn into_c_string(s: String) -> *mut c_char {
    // Replace any embedded NUL defensively so CString::new never panics across FFI.
    let clean = if s.as_bytes().contains(&0) {
        s.replace('\0', "")
    } else {
        s
    };
    match CString::new(clean) {
        Ok(c) => c.into_raw(),
        Err(_) => std::ptr::null_mut(),
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_core_version() -> *const c_char {
    VERSION_C.as_ptr() as *const c_char
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_free_str(ptr: *mut c_char) {
    if !ptr.is_null() {
        unsafe {
            let _ = CString::from_raw(ptr);
        }
    }
}

// ---- Typo exports ----

#[unsafe(no_mangle)]
pub extern "C" fn yaver_damerau_levenshtein(
    a_ptr: *const u8,
    a_len: usize,
    b_ptr: *const u8,
    b_len: usize,
    limit: i32,
) -> i32 {
    let a = str_from_raw(a_ptr, a_len);
    let b = str_from_raw(b_ptr, b_len);
    let lim = if limit < 0 { None } else { Some(limit as usize) };
    typo::damerau_levenshtein(a, b, lim) as i32
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_fold_tr(s_ptr: *const u8, s_len: usize) -> *mut c_char {
    let s = str_from_raw(s_ptr, s_len);
    into_c_string(typo::fold_tr(s))
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_effective_distance_json(
    q_json_ptr: *const u8,
    q_json_len: usize,
    a_json_ptr: *const u8,
    a_json_len: usize,
) -> *mut c_char {
    let q = str_from_raw(q_json_ptr, q_json_len);
    let a = str_from_raw(a_json_ptr, a_json_len);
    into_c_string(typo::effective_distance_json(q, a))
}

// ---- SSRF exports ----

#[unsafe(no_mangle)]
pub extern "C" fn yaver_ssrf_inspect_host(host_ptr: *const u8, host_len: usize) -> *mut c_char {
    let host = str_from_raw(host_ptr, host_len);
    into_c_string(ssrf::inspect_host_json(host))
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_ssrf_classify_host(
    host_ptr: *const u8,
    host_len: usize,
    out_ip_16: *mut u8,
) -> u32 {
    let host = str_from_raw(host_ptr, host_len);
    let mut buf = [0u8; 16];
    let flags = ssrf::classify_host_packed(host, &mut buf);
    if !out_ip_16.is_null() {
        unsafe {
            std::ptr::copy_nonoverlapping(buf.as_ptr(), out_ip_16, 16);
        }
    }
    flags
}

// ---- Sensitive text exports ----

#[unsafe(no_mangle)]
pub extern "C" fn yaver_sensitive_fast_mask(s_ptr: *const u8, s_len: usize) -> u32 {
    let s = str_from_raw(s_ptr, s_len);
    sensitive::fast_candidate_mask(s)
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_luhn_valid(s_ptr: *const u8, s_len: usize) -> i32 {
    let s = str_from_raw(s_ptr, s_len);
    if sensitive::luhn_valid_card(s) { 1 } else { 0 }
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_tckn_valid(s_ptr: *const u8, s_len: usize) -> i32 {
    let s = str_from_raw(s_ptr, s_len);
    if sensitive::tckn_valid(s) { 1 } else { 0 }
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_mask_personal(s_ptr: *const u8, s_len: usize) -> *mut c_char {
    let s = str_from_raw(s_ptr, s_len);
    into_c_string(sensitive::mask_personal(s))
}

// ---- Proc / Sysfs telemetry & workload exports ----

#[unsafe(no_mangle)]
pub extern "C" fn yaver_scan_proc_workloads() -> *mut c_char {
    into_c_string(proc_scan::scan_proc_workloads_json())
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_read_hwmon_sensors(sysroot_ptr: *const u8, sysroot_len: usize) -> *mut c_char {
    let sysroot = str_from_raw(sysroot_ptr, sysroot_len);
    let root = if sysroot.is_empty() { "/sys" } else { sysroot };
    into_c_string(proc_scan::read_hwmon_sensors_json(root))
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_read_gpu_busy(sysroot_ptr: *const u8, sysroot_len: usize) -> i32 {
    let sysroot = str_from_raw(sysroot_ptr, sysroot_len);
    let root = if sysroot.is_empty() { "/sys" } else { sysroot };
    proc_scan::read_gpu_busy_percent(root)
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_read_mem_pressure() -> *mut c_char {
    into_c_string(proc_scan::read_mem_pressure_json())
}

// ---- Guardian fast file scanner exports ----

#[unsafe(no_mangle)]
pub extern "C" fn yaver_inspect_file(path_ptr: *const u8, path_len: usize) -> *mut c_char {
    let path = str_from_raw(path_ptr, path_len);
    into_c_string(file_scan::inspect_file_json(path))
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_inspect_file_ex(
    path_ptr: *const u8,
    path_len: usize,
    compute_sha256: i32,
    compute_entropy: i32,
    max_bytes: u64,
) -> *mut c_char {
    let path = str_from_raw(path_ptr, path_len);
    into_c_string(file_scan::inspect_file_json_ex(
        path,
        compute_sha256 != 0,
        compute_entropy != 0,
        max_bytes,
    ))
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_inspect_bytes(
    data_ptr: *const u8,
    data_len: usize,
    compute_sha256: i32,
    compute_entropy: i32,
) -> *mut c_char {
    let data = bytes_from_raw(data_ptr, data_len);
    into_c_string(file_scan::inspect_bytes_json(
        data,
        compute_sha256 != 0,
        compute_entropy != 0,
    ))
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_shannon_entropy(data_ptr: *const u8, data_len: usize) -> f64 {
    let data = bytes_from_raw(data_ptr, data_len);
    file_scan::shannon_entropy(data)
}

// ---- File search exports ----

#[unsafe(no_mangle)]
pub extern "C" fn yaver_find_names(
    request_ptr: *const u8,
    request_len: usize,
    ask: Option<file_find::AskPython>,
) -> *mut c_char {
    let request = str_from_raw(request_ptr, request_len);
    match ask.and_then(|ask| file_find::find_names_json(request, ask)) {
        Some(found) => into_c_string(found),
        None => std::ptr::null_mut(),
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_words_in_text(
    text_ptr: *const u8,
    text_len: usize,
    words_ptr: *const u8,
    words_len: usize,
) -> i32 {
    file_find::words_in_text(bytes_from_raw(text_ptr, text_len), str_from_raw(words_ptr, words_len))
}

// ---- Turkish text exports ----

#[unsafe(no_mangle)]
pub extern "C" fn yaver_tr_tokens(text_ptr: *const u8, text_len: usize) -> *mut c_char {
    into_c_string(turkish_nlp::tokens(str_from_raw(text_ptr, text_len)))
}

// ---- Path guard exports ----

#[unsafe(no_mangle)]
pub extern "C" fn yaver_path_is_credential(path_ptr: *const u8, path_len: usize) -> i32 {
    let path = str_from_raw(path_ptr, path_len);
    if path_guard::is_credential_path(path) { 1 } else { 0 }
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_path_check_trusted(
    path_ptr: *const u8,
    path_len: usize,
    allowed_uids_ptr: *const u8,
    allowed_uids_len: usize,
    owner_is_zero: i32,
    is_dir: i32,
    follow_symlinks: i32,
) -> *mut c_char {
    let path = str_from_raw(path_ptr, path_len);
    let uids = str_from_raw(allowed_uids_ptr, allowed_uids_len);
    into_c_string(path_guard::check_trusted_path_json(
        path,
        uids,
        owner_is_zero != 0,
        is_dir != 0,
        follow_symlinks != 0,
    ))
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_path_check_boundary(
    cand_ptr: *const u8,
    cand_len: usize,
    bound_ptr: *const u8,
    bound_len: usize,
) -> *mut c_char {
    let cand = str_from_raw(cand_ptr, cand_len);
    let bound = str_from_raw(bound_ptr, bound_len);
    into_c_string(path_guard::check_boundary_json(cand, bound))
}

// ---- Audit ring & ALPM log exports ----

#[unsafe(no_mangle)]
pub extern "C" fn yaver_audit_append_jsonl(
    path_ptr: *const u8,
    path_len: usize,
    entry_ptr: *const u8,
    entry_len: usize,
    max_entries: usize,
    with_chain: i32,
) -> *mut c_char {
    let path = str_from_raw(path_ptr, path_len);
    let entry = str_from_raw(entry_ptr, entry_len);
    into_c_string(audit_ring::append_jsonl_ring_json(
        path,
        entry,
        max_entries,
        with_chain != 0,
    ))
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_audit_verify_chain(lines_ptr: *const u8, lines_len: usize) -> *mut c_char {
    let lines = str_from_raw(lines_ptr, lines_len);
    into_c_string(audit_ring::verify_chain_json(lines))
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_audit_parse_alpm_log(data_ptr: *const u8, data_len: usize) -> *mut c_char {
    let bytes = bytes_from_raw(data_ptr, data_len);
    let text = String::from_utf8_lossy(bytes);
    into_c_string(audit_ring::parse_alpm_log_json(&text))
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_audit_mask_mac(text_ptr: *const u8, text_len: usize) -> *mut c_char {
    let text = str_from_raw(text_ptr, text_len);
    into_c_string(audit_ring::mask_mac_addresses(text))
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_audit_strip_ansi_ctrl(text_ptr: *const u8, text_len: usize) -> *mut c_char {
    let text = str_from_raw(text_ptr, text_len);
    into_c_string(audit_ring::strip_ansi_and_ctrl(text))
}

// ---- Screen diff & signature exports ----

#[unsafe(no_mangle)]
pub extern "C" fn yaver_screen_changed_regions(
    old_ptr: *const u8,
    old_len: usize,
    new_ptr: *const u8,
    new_len: usize,
    width: usize,
    height: usize,
    lines_ptr: *const u8,
    lines_len: usize,
    max_share: f64,
    max_regions: usize,
) -> *mut c_char {
    let old = bytes_from_raw(old_ptr, old_len);
    let new = bytes_from_raw(new_ptr, new_len);
    let lines = str_from_raw(lines_ptr, lines_len);
    into_c_string(screen_ops::changed_regions_json(
        old,
        new,
        width,
        height,
        lines,
        max_share,
        max_regions,
    ))
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_screen_same_place(
    old_ptr: *const u8,
    old_len: usize,
    new_ptr: *const u8,
    new_len: usize,
    width: usize,
    height: usize,
    left: i32,
    top: i32,
    right: i32,
    bottom: i32,
) -> i32 {
    let old = bytes_from_raw(old_ptr, old_len);
    let new = bytes_from_raw(new_ptr, new_len);
    if screen_ops::same_place(old, new, width, height, left, top, right, bottom) {
        1
    } else {
        0
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_screen_scrolled_by(
    old_ptr: *const u8,
    old_len: usize,
    new_ptr: *const u8,
    new_len: usize,
    width: usize,
    height: usize,
) -> i32 {
    let old = bytes_from_raw(old_ptr, old_len);
    let new = bytes_from_raw(new_ptr, new_len);
    screen_ops::scrolled_by(old, new, width, height)
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_screen_rgb_different(
    left_ptr: *const u8,
    left_len: usize,
    right_ptr: *const u8,
    right_len: usize,
) -> i32 {
    let left = bytes_from_raw(left_ptr, left_len);
    let right = bytes_from_raw(right_ptr, right_len);
    if screen_ops::rgb_different(left, right) {
        1
    } else {
        0
    }
}

#[inline]
fn f32_slice_from_raw<'a>(ptr: *const f32, len: usize) -> Option<&'a [f32]> {
    if ptr.is_null() || len == 0 || !ptr.is_aligned() {
        return None;
    }
    Some(unsafe { slice::from_raw_parts(ptr, len) })
}

#[inline]
unsafe fn write_patch_out(
    out_score: *mut f64,
    out_x: *mut i32,
    out_y: *mut i32,
    score: f64,
    x: i32,
    y: i32,
) {
    if !out_score.is_null() {
        unsafe { *out_score = score; }
    }
    if !out_x.is_null() {
        unsafe { *out_x = x; }
    }
    if !out_y.is_null() {
        unsafe { *out_y = y; }
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_screen_find_patch(
    hay_ptr: *const f32,
    hay_len: usize,
    hay_w: usize,
    hay_h: usize,
    part_ptr: *const f32,
    part_len: usize,
    part_w: usize,
    part_h: usize,
    out_score: *mut f64,
    out_x: *mut i32,
    out_y: *mut i32,
) -> i32 {
    let Some(hay) = f32_slice_from_raw(hay_ptr, hay_len) else {
        unsafe { write_patch_out(out_score, out_x, out_y, 0.0, 0, 0); }
        return 0;
    };
    let Some(part) = f32_slice_from_raw(part_ptr, part_len) else {
        unsafe { write_patch_out(out_score, out_x, out_y, 0.0, 0, 0); }
        return 0;
    };
    match screen_ops::find_patch(hay, hay_w, hay_h, part, part_w, part_h) {
        Some((score, x, y)) => {
            unsafe { write_patch_out(out_score, out_x, out_y, score, x, y); }
            1
        }
        None => {
            unsafe { write_patch_out(out_score, out_x, out_y, 0.0, 0, 0); }
            0
        }
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_screen_area_new(
    hay_ptr: *const f32,
    hay_len: usize,
    hay_w: usize,
    hay_h: usize,
) -> *mut std::ffi::c_void {
    let Some(hay) = f32_slice_from_raw(hay_ptr, hay_len) else {
        return std::ptr::null_mut();
    };
    match screen_ops::PatchArea::new(hay, hay_w, hay_h) {
        Some(area) => Box::into_raw(Box::new(area)) as *mut std::ffi::c_void,
        None => std::ptr::null_mut(),
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_screen_area_best(
    ctx: *mut std::ffi::c_void,
    part_ptr: *const f32,
    part_len: usize,
    part_w: usize,
    part_h: usize,
    out_score: *mut f64,
    out_x: *mut i32,
    out_y: *mut i32,
) -> i32 {
    if ctx.is_null() {
        unsafe { write_patch_out(out_score, out_x, out_y, 0.0, 0, 0); }
        return 0;
    }
    let Some(part) = f32_slice_from_raw(part_ptr, part_len) else {
        unsafe { write_patch_out(out_score, out_x, out_y, 0.0, 0, 0); }
        return 0;
    };
    let area = unsafe { &*(ctx as *const screen_ops::PatchArea) };
    match area.best(part, part_w, part_h) {
        Some((score, x, y)) => {
            unsafe { write_patch_out(out_score, out_x, out_y, score, x, y); }
            1
        }
        None => {
            unsafe { write_patch_out(out_score, out_x, out_y, 0.0, 0, 0); }
            0
        }
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_screen_area_free(ctx: *mut std::ffi::c_void) {
    if !ctx.is_null() {
        unsafe {
            let _ = Box::from_raw(ctx as *mut screen_ops::PatchArea);
        }
    }
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_screen_area_best_batch(
    ctx: *mut std::ffi::c_void,
    count: usize,
    part_ptrs: *const *const f32,
    part_lens: *const usize,
    part_ws: *const usize,
    part_hs: *const usize,
    out_scores: *mut f64,
    out_xs: *mut i32,
    out_ys: *mut i32,
) -> i32 {
    if ctx.is_null()
        || part_ptrs.is_null()
        || part_lens.is_null()
        || part_ws.is_null()
        || part_hs.is_null()
        || out_scores.is_null()
        || out_xs.is_null()
        || out_ys.is_null()
    {
        return 0;
    }
    if count == 0 {
        return 1;
    }
    let ptrs = unsafe { slice::from_raw_parts(part_ptrs, count) };
    let lens = unsafe { slice::from_raw_parts(part_lens, count) };
    let ws = unsafe { slice::from_raw_parts(part_ws, count) };
    let hs = unsafe { slice::from_raw_parts(part_hs, count) };

    let mut parts: Vec<(&[f32], usize, usize)> = Vec::with_capacity(count);
    for i in 0..count {
        let Some(s) = f32_slice_from_raw(ptrs[i], lens[i]) else {
            return 0;
        };
        parts.push((s, ws[i], hs[i]));
    }

    let area = unsafe { &*(ctx as *const screen_ops::PatchArea) };
    let res = area.best_batch(&parts);
    if res.len() != count {
        return 0;
    }
    let scores = unsafe { slice::from_raw_parts_mut(out_scores, count) };
    let xs = unsafe { slice::from_raw_parts_mut(out_xs, count) };
    let ys = unsafe { slice::from_raw_parts_mut(out_ys, count) };
    for (i, item) in res.into_iter().enumerate() {
        let Some((sc, x, y)) = item else {
            return 0;
        };
        scores[i] = sc;
        xs[i] = x;
        ys[i] = y;
    }
    1
}

// ---- Text guard exports ----

#[unsafe(no_mangle)]
pub extern "C" fn yaver_text_detect_injection(text_ptr: *const u8, text_len: usize) -> i32 {
    let text = str_from_raw(text_ptr, text_len);
    text_guard::detect_prompt_injection_level(text)
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_text_prescan_injection(text_ptr: *const u8, text_len: usize) -> i32 {
    let text = str_from_raw(text_ptr, text_len);
    text_guard::prescan_prompt_injection(text)
}

#[unsafe(no_mangle)]
pub extern "C" fn yaver_text_is_secret_payload(text_ptr: *const u8, text_len: usize) -> i32 {
    let text = str_from_raw(text_ptr, text_len);
    if text_guard::is_actual_secret_payload(text) {
        1
    } else {
        0
    }
}
