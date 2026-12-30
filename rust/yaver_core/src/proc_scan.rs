//! Fast zero-subprocess Linux `/proc` and `/sys` telemetry & workload scanner.

use serde_json::{Value, json};
use std::collections::HashSet;
use std::fs;
use std::io::Read;
use std::path::Path;

const GAME_PROCS: &[&str] = &[
    "cs2", "csgo_linux64", "dota2", "hl2_linux", "tf_linux64", "portal2_linux",
    "gamescope", "gamemoderun", "mangohud", "wine-preloader", "wine64-preloader",
    "wineserver", "pressure-vessel", "factorio", "cyberpunk2077.exe",
    "eldenring.exe", "baldursgate3", "bg3", "bg3_dx11.exe", "valorant",
    "minecraft-launcher", "witcher3.exe", "gta5.exe", "rdr2.exe",
    "apex", "overwatch.exe", "rocketleague.exe", "rustclient", "helldivers2.exe",
    "starfield.exe", "pubg", "warframe.x64.exe", "pathofexile", "diablo",
    "x4", "stellaris", "eu4", "hoi4", "ck3", "civ6", "subnautica",
    "terraria", "stardewvalley", "valheim", "palworld", "enshrouded",
];

const HEAVY_PROCS: &[&str] = &[
    "blender", "resolve", "kdenlive", "obs", "obs-studio", "handbrake",
    "ffmpeg", "clang++", "cc1plus", "rustc", "cargo", "ld.lld", "mold",
];

const SKIP_CMDLINE_COMMS: &[&str] = &[
    "python", "python3", "bash", "sh", "zsh", "fish", "yaver", "agy", "codex", "claude", "node",
];

pub fn scan_proc_workloads_json() -> String {
    let mut games: Vec<String> = Vec::new();
    let mut heavy: Vec<String> = Vec::new();
    let mut seen_g: HashSet<String> = HashSet::new();
    let mut seen_h: HashSet<String> = HashSet::new();

    let Ok(entries) = fs::read_dir("/proc") else {
        return json!({"games": [], "heavy": []}).to_string();
    };

    let mut cmd_buf = [0u8; 512];
    for entry in entries.flatten() {
        let name = entry.file_name();
        let Some(name_str) = name.to_str() else { continue };
        if !name_str.bytes().all(|b| b.is_ascii_digit()) {
            continue;
        }
        let path = entry.path();
        let Ok(raw_comm) = fs::read_to_string(path.join("comm")) else {
            continue;
        };
        let comm = raw_comm.trim().to_lowercase();
        if comm.is_empty() {
            continue;
        }
        if GAME_PROCS.contains(&comm.as_str()) {
            if seen_g.insert(comm.clone()) {
                games.push(comm);
            }
            continue;
        }
        if HEAVY_PROCS.contains(&comm.as_str()) {
            if seen_h.insert(comm.clone()) {
                heavy.push(comm);
            }
            continue;
        }
        if SKIP_CMDLINE_COMMS.contains(&comm.as_str()) {
            continue;
        }
        let Ok(mut f) = fs::File::open(path.join("cmdline")) else {
            continue;
        };
        let Ok(n) = f.read(&mut cmd_buf) else {
            continue;
        };
        if n == 0 {
            continue;
        }
        for b in &mut cmd_buf[..n] {
            if *b == 0 {
                *b = b' ';
            }
        }
        let low_cmd = String::from_utf8_lossy(&cmd_buf[..n]).to_lowercase();
        if comm == "javaw" {
            const MARKERS: &[&str] = &["minecraft", "steamapps", "curseforge", "prismlauncher", "lwjgl"];
            if MARKERS.iter().any(|m| low_cmd.contains(m)) && seen_g.insert(comm.clone()) {
                games.push(comm);
            }
            continue;
        }
        if comm == "reaper" {
            const MARKERS: &[&str] = &["steam-runtime", "pressure-vessel", "steamapps"];
            if MARKERS.iter().any(|m| low_cmd.contains(m)) && seen_g.insert(comm.clone()) {
                games.push(comm);
            }
            continue;
        }
        if (low_cmd.contains("steamapps/common/") || low_cmd.contains("steamapps\\common\\"))
            && !low_cmd.contains("steamwebhelper")
            && !comm.contains("steamlinuxruntime")
            && seen_g.insert(comm.clone())
        {
            games.push(comm);
        }
    }

    json!({ "games": games, "heavy": heavy }).to_string()
}

#[inline]
fn round_1(v: f64) -> f64 {
    (v * 10.0).round_ties_even() / 10.0
}

fn read_number(path: &Path) -> Option<f64> {
    let raw = fs::read_to_string(path).ok()?;
    let val: f64 = raw.trim().parse().ok()?;
    if val.is_finite() { Some(val) } else { None }
}

fn read_text(path: &Path, default: &str) -> String {
    match fs::read_to_string(path) {
        Ok(s) => s.trim().chars().take(120).collect(),
        Err(_) => default.to_string(),
    }
}

pub fn read_hwmon_sensors_json(sysroot: &str) -> String {
    let hwmon_root = Path::new(sysroot).join("class/hwmon");
    let mut temperatures: Vec<Value> = Vec::new();
    let mut fans: Vec<Value> = Vec::new();

    let Ok(rd) = fs::read_dir(&hwmon_root) else {
        return json!({"temperatures": [], "fans": []}).to_string();
    };
    let mut hw_dirs: Vec<_> = rd
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.file_name().and_then(|n| n.to_str()).is_some_and(|n| n.starts_with("hwmon")))
        .collect();
    hw_dirs.sort();

    for hw in hw_dirs {
        let fallback_name = hw.file_name().and_then(|n| n.to_str()).unwrap_or("hwmon");
        let name = read_text(&hw.join("name"), fallback_name);
        let device = fs::canonicalize(hw.join("device"))
            .ok()
            .and_then(|p| p.to_str().map(str::to_string))
            .unwrap_or_default();

        let Ok(entries) = fs::read_dir(&hw) else {
            continue;
        };
        let mut temp_paths = Vec::new();
        let mut fan_paths = Vec::new();
        for ent in entries.flatten() {
            let fname = ent.file_name();
            let Some(s) = fname.to_str() else { continue };
            if s.starts_with("temp") && s.ends_with("_input") {
                temp_paths.push(ent.path());
            } else if s.starts_with("fan") && s.ends_with("_input") {
                fan_paths.push(ent.path());
            }
        }
        temp_paths.sort();
        fan_paths.sort();

        for path in temp_paths {
            let Some(val) = read_number(&path) else { continue };
            let c = val / 1000.0;
            if !(-30.0..=150.0).contains(&c) {
                continue;
            }
            let fname = path.file_name().and_then(|n| n.to_str()).unwrap_or("");
            let stem = fname.strip_suffix("_input").unwrap_or(fname);
            let label = read_text(&hw.join(format!("{stem}_label")), stem);
            let max_v = read_number(&hw.join(format!("{stem}_max")))
                .map(|x| x / 1000.0)
                .filter(|x| (20.0..=150.0).contains(x))
                .map(round_1);
            let crit_v = read_number(&hw.join(format!("{stem}_crit")))
                .map(|x| x / 1000.0)
                .filter(|x| (20.0..=150.0).contains(x))
                .map(round_1);

            let mut item = json!({
                "name": name,
                "label": label,
                "value": round_1(c),
                "source": path.to_string_lossy(),
                "device": device,
                "max": max_v,
                "crit": crit_v,
            });
            if name == "nvme" && label != "Composite" {
                let extra = if max_v.is_some() {
                    ""
                } else {
                    " Cihaz bu sensör için geçerli bir eşik bildirmiyor."
                };
                item["vendorDefined"] = json!(true);
                item["note"] = json!(format!(
                    "Üretici tanımlı ek NVMe sensörü; neyi ölçtüğü belgelenmemiştir. Sıcaklık uyarıları yalnız Composite değerine ve cihazın bildirdiği eşiklere göre verilir.{extra}"
                ));
            }
            temperatures.push(item);
        }

        for path in fan_paths {
            let val = read_number(&path);
            let valid = val.is_some_and(|v| v > 0.0 && v <= 30000.0);
            let stem = path.file_stem().and_then(|n| n.to_str()).unwrap_or("");
            fans.push(json!({
                "name": name,
                "label": stem,
                "value": if valid { val.map(|v| v as i64) } else { None },
                "rawValue": val,
                "source": path.to_string_lossy(),
                "device": device,
                "status": if valid { "Ölçüldü" } else { "Ölçülemiyor; sıfır değer fanın durduğunu doğrulamaz" },
            }));
        }
    }

    json!({"temperatures": temperatures, "fans": fans}).to_string()
}

pub fn read_gpu_busy_percent(sysroot: &str) -> i32 {
    let drm = Path::new(sysroot).join("class/drm");
    let Ok(rd) = fs::read_dir(&drm) else {
        return -1;
    };
    let mut peak = -1;
    for ent in rd.flatten() {
        let busy = ent.path().join("device/gpu_busy_percent");
        if let Ok(raw) = fs::read_to_string(&busy)
            && let Ok(val) = raw.trim().parse::<i32>()
            && (0..=100).contains(&val)
            && val > peak
        {
            peak = val;
        }
    }
    peak
}

pub fn read_mem_pressure_json() -> String {
    let mut mem_total_mib: Option<f64> = None;
    let mut mem_avail_mib: Option<f64> = None;
    let mut mem_free_mib: Option<f64> = None;
    let mut cached_mib: Option<f64> = None;
    let mut buffers_mib: Option<f64> = None;
    let mut sreclaimable_mib: Option<f64> = None;
    let mut psi_some_avg10: Option<f64> = None;

    if let Ok(raw) = fs::read_to_string("/proc/meminfo") {
        for line in raw.lines().take(40) {
            let mut parts = line.split_whitespace();
            let Some(key) = parts.next() else { continue };
            let Some(kb_str) = parts.next() else { continue };
            let Ok(kb) = kb_str.parse::<u64>() else { continue };
            let mib = round_1(kb as f64 / 1024.0);
            match key {
                "MemTotal:" => mem_total_mib = Some(mib),
                "MemAvailable:" => mem_avail_mib = Some(mib),
                "MemFree:" => mem_free_mib = Some(mib),
                "Cached:" => cached_mib = Some(mib),
                "Buffers:" => buffers_mib = Some(mib),
                "SReclaimable:" => sreclaimable_mib = Some(mib),
                _ => {}
            }
        }
    }
    if let Ok(raw) = fs::read_to_string("/proc/pressure/memory") {
        for line in raw.lines() {
            if line.starts_with("some ") {
                for tok in line.split_whitespace().skip(1) {
                    if let Some(val_str) = tok.strip_prefix("avg10=")
                        && let Ok(v) = val_str.parse::<f64>()
                    {
                        psi_some_avg10 = Some(v);
                        break;
                    }
                }
                break;
            }
        }
    }
    let mem_avail_pct = match (mem_total_mib, mem_avail_mib) {
        (Some(tot), Some(av)) if tot > 0.0 => Some(round_1((av / tot) * 100.0)),
        _ => None,
    };
    let pressure = mem_avail_mib.is_some_and(|m| m < 2560.0)
        || psi_some_avg10.is_some_and(|p| p >= 8.0);
    json!({
        "mem_total_mib": mem_total_mib,
        "mem_available_mib": mem_avail_mib,
        "mem_available_pct": mem_avail_pct,
        "mem_free_mib": mem_free_mib,
        "cached_mib": cached_mib,
        "buffers_mib": buffers_mib,
        "sreclaimable_mib": sreclaimable_mib,
        "psi_mem_some_avg10": psi_some_avg10,
        "memory_pressure": pressure,
    })
    .to_string()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_mem_pressure_schema() {
        let parsed: Value = serde_json::from_str(&read_mem_pressure_json()).unwrap();
        assert!(parsed.get("memory_pressure").is_some());
        assert!(parsed.get("mem_available_mib").is_some());
        assert!(parsed.get("mem_total_mib").is_some());
    }

    #[test]
    fn test_hwmon_and_gpu_fake_sysroot() {
        let tmp = std::env::temp_dir().join(format!("yaver_proc_scan_test_{}", std::process::id()));
        let hw0 = tmp.join("class/hwmon/hwmon0");
        let drm0 = tmp.join("class/drm/card0/device");
        let _ = fs::remove_dir_all(&tmp);
        fs::create_dir_all(&hw0).unwrap();
        fs::create_dir_all(&drm0).unwrap();
        fs::write(hw0.join("name"), "k10temp\n").unwrap();
        fs::write(hw0.join("temp1_input"), "47500\n").unwrap();
        fs::write(hw0.join("temp1_label"), "Tctl\n").unwrap();
        fs::write(hw0.join("temp1_max"), "90000\n").unwrap();
        fs::write(hw0.join("fan1_input"), "1450\n").unwrap();
        fs::write(drm0.join("gpu_busy_percent"), "37\n").unwrap();

        let res: Value = serde_json::from_str(&read_hwmon_sensors_json(tmp.to_str().unwrap())).unwrap();
        assert_eq!(res["temperatures"][0]["label"], "Tctl");
        assert_eq!(res["temperatures"][0]["value"], 47.5);
        assert_eq!(res["fans"][0]["value"], 1450);
        assert_eq!(read_gpu_busy_percent(tmp.to_str().unwrap()), 37);

        let _ = fs::remove_dir_all(&tmp);
    }
}
