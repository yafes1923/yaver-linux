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
}
