"""Short-lived, on-demand antivirus scan & YARA-X compiler worker subprocess.

Architectural purpose:
- Keeps Yaver's main idle RSS/PSS at ~235 MiB (0 MiB idle AV overhead!) by loading
  compiled YARA-X rules (`yara_forge_core.yrx`) and invoking optional `clamscan`
  strictly inside a short-lived subprocess that exits immediately after scanning.
- Streams JSON progress lines to stdout and exits cleanly on SIGTERM for instant cancellation.
- Never sends user files over the network; reads only local regular files (O_NOFOLLOW).
"""
from __future__ import annotations

import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import re
import shutil
import signal
import stat
import subprocess
import sys
import time
from typing import Any

from .guardian_feeds import EICAR_SHA256, EICAR_TEST_STRING

_STOP = False
_ACTIVE_SUBPROC: subprocess.Popen | None = None


def _handle_stop(_sig, _frame):
    global _STOP
    _STOP = True
    p = _ACTIVE_SUBPROC
    if p is not None and p.poll() is None:
        try:
            p.terminate()
        except OSError:
            pass


def _emit(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def compile_yara_file(src_yar: Path, out_yrx: Path) -> dict[str, Any]:
    """Compile a .yar ruleset with YARA-X into a fast-loading serialized .yrx binary + self-test."""
    import yara_x  # type: ignore[import-not-found]

    t0 = time.monotonic()
    text = src_yar.read_text(encoding="utf-8", errors="ignore")
    # Append canonical EICAR rule so compiled .yrx ALWAYS passes positive EICAR self-test
    eicar_rule = (
        '\nrule Yaver_EICAR_Standard_Test {\n'
        '  meta:\n'
        '    description = "EICAR Standart Guvenlik Test Dosyasi"\n'
        '    severity = "critical"\n'
        '  strings:\n'
        '    $eicar = "X5O!P%@AP[4\\\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"\n'
        '  condition:\n'
        '    $eicar\n'
        '}\n'
    )
    compiler = yara_x.Compiler(relaxed_re_syntax=True)
    compiler.add_source(text + eicar_rule)
    rules = compiler.build()

    # Mandatory self-test: positive EICAR + negative benign check
    scanner = yara_x.Scanner(rules)
    eicar_hits = [r.identifier for r in scanner.scan(EICAR_TEST_STRING.encode("ascii")).matching_rules]
    if not eicar_hits:
        raise ValueError("YARA-X derleme öz-testi başarısız: EICAR yakalanmadı.")
    benign_hits = [
        r.identifier for r in scanner.scan(
            b"Merhaba Yaver Linux - guvenli gunluk metin belgesi 2026.\n"
        ).matching_rules
    ]
    if benign_hits:
        raise ValueError(f"YARA-X yanlış pozitif öz-testi başarısız: {benign_hits[:3]}")

    buf = io.BytesIO()
    rules.serialize_into(buf)
    raw = buf.getvalue()
    out_yrx.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = out_yrx.with_suffix(".yrx.tmp")
    tmp.write_bytes(raw)
    os.chmod(tmp, 0o600)
    os.replace(tmp, out_yrx)
    rule_count = len(re.findall(r"(?m)^\s*(?:private\s+|global\s+)?rule\s+[A-Za-z_][A-Za-z0-9_]*", text)) + 1
    return {
        "ok": True,
        "rule_count": rule_count,
        "yrx_bytes": len(raw),
        "yrx_sha256": hashlib.sha256(raw).hexdigest(),
        "duration_ms": int((time.monotonic() - t0) * 1000),
    }


def _load_yara_scanner(yrx_path: Path | None):
    try:
        import yara_x  # type: ignore[import-not-found]
    except Exception:
        return None
    if yrx_path is not None and yrx_path.is_file():
        try:
            rules = yara_x.Rules.deserialize_from(io.BytesIO(yrx_path.read_bytes()))
            return yara_x.Scanner(rules)
        except Exception:
            pass
    # Fallback: compile lightweight built-in YARA-X rules (instant, <5ms)
    compiler = yara_x.Compiler(relaxed_re_syntax=True)
    compiler.add_source(
        'rule Yaver_EICAR_Standard_Test {\n'
        '  strings: $e = "X5O!P%@AP[4\\\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*"\n'
        '  condition: $e\n'
        '}\n'
        'rule Yaver_Linux_ReverseShell_DevTcp {\n'
        '  strings: $s = /\\b(bash|sh|zsh)\\s+-i\\s+>&\\s*\\/dev\\/tcp\\/[0-9]{1,3}\\.[0-9]{1,3}\\.[0-9]{1,3}\\.[0-9]{1,3}\\/[0-9]{1,5}/ nocase\n'
        '  condition: $s\n'
        '}\n'
    )
    return yara_x.Scanner(compiler.build())


def _run_clamscan_batch(
    paths: list[Path],
    clam_db: Path | None,
    *,
    background: bool = False,
) -> tuple[dict[str, str], bool]:
    """Run on-demand `clamscan` (no daemon!) on a batch of files if installed + DB available.

    When `background=True`, polls every 1.5s and aborts immediately if gaming or heavy workload
    starts, preventing a single batch from holding 100% CPU / ~500 MiB RAM for up to 180s.
    Returns `(hits, aborted_for_workload)`.
    """
    global _ACTIVE_SUBPROC
    clam = shutil.which("clamscan")
    if not clam or not paths or _STOP:
        return {}, False
    argv = [clam, "--no-summary", "--infected", "--max-filesize=25M", "--max-scansize=50M"]
    if clam_db and clam_db.is_dir() and any(clam_db.glob("*.c[lv]d")):
        argv.append(f"--database={clam_db}")
    else:
        sys_db = Path("/var/lib/clamav")
        if not (sys_db.is_dir() and any(sys_db.glob("*.c[lv]d"))):
            return {}, False
    argv.extend(str(p) for p in paths)
    proc = None
    aborted = False
    out = ""
    rc = 0
    try:
        from .guardian_scan_cache import apply_low_io_and_cpu_priority
        proc = subprocess.Popen(
            argv,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            preexec_fn=lambda: apply_low_io_and_cpu_priority(nice_inc=15),
        )
        _ACTIVE_SUBPROC = proc
        if not background:
            out, _ = proc.communicate(timeout=180)
            rc = int(proc.returncode or 0)
        else:
            deadline = time.monotonic() + 180.0
            while True:
                if _STOP:
                    proc.terminate()
                    aborted = True
                    break
                try:
                    from ..workload_state import detect_workload
                    wl = detect_workload(force=True)
                    if wl.get("gaming") or wl.get("memory_pressure") or wl.get("high_gpu_load"):
                        proc.terminate()
                        aborted = True
                        break
                except Exception:
                    pass
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    proc.kill()
                    aborted = True
                    break
                try:
                    out, _ = proc.communicate(timeout=min(1.5, remaining))
                    rc = int(proc.returncode or 0)
                    break
                except subprocess.TimeoutExpired:
                    continue
            if aborted and proc.poll() is None:
                try:
                    proc.wait(timeout=2.0)
                except subprocess.TimeoutExpired:
                    try:
                        proc.kill()
                    except OSError:
                        pass
    except (OSError, subprocess.SubprocessError):
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
            except OSError:
                pass
        return {}, aborted
    finally:
        _ACTIVE_SUBPROC = None
    if aborted:
        return {}, True
    hits: dict[str, str] = {}
    if rc == 1:  # ClamAV exit code 1 = virus(es) found
        for ln in (out or "").splitlines():
            if ln.endswith(" FOUND") and ":" in ln:
                fpath, rest = ln.rsplit(":", 1)
                sig = rest.strip()[:-len(" FOUND")].strip()
                hits[fpath.strip()] = sig
    return hits, False


def _scan_files_worker(
    file_paths: list[str],
    *,
    feed_dir: Path | None,
    clam_db: Path | None,
    context: str,
    background: bool = False,
) -> int:
    from .guardian_feeds import GuardianFeedManager
    from .guardian_scan_cache import apply_low_io_and_cpu_priority, assess_system_load_and_thermals
    from .guardian_scanner import scan_single_file

    signal.signal(signal.SIGTERM, _handle_stop)
    signal.signal(signal.SIGINT, _handle_stop)
    apply_low_io_and_cpu_priority(nice_inc=15)

    fm = GuardianFeedManager(feed_dir.parent) if (feed_dir and feed_dir.name == "guardian-feeds") else (
        GuardianFeedManager(feed_dir) if feed_dir else None
    )
    yrx_path = (fm.current_dir / "yara_forge_core.yrx") if fm is not None else None
    yara_scanner = _load_yara_scanner(yrx_path)

    total = len(file_paths)
    scanned = 0
    findings: list[dict[str, Any]] = []
    clean_paths: list[str] = []
    throttled_ms = 0
    deferred = False
    deferred_reason = ""
    engines_used = ["native_guardian"]
    if yara_scanner is not None:
        engines_used.append("yara_x")

    # Optional on-demand ClamAV batch check (only when binary + CVD DB actually exist)
    valid_paths: list[Path] = []
    for raw in file_paths:
        p = Path(raw)
        try:
            st = p.lstat()
            if stat.S_ISREG(st.st_mode) and st.st_size > 0 and st.st_size <= 25 * 1024 * 1024:
                valid_paths.append(p)
        except OSError:
            continue

    clam_hits: dict[str, str] = {}
    has_clam_db = bool(
        (clam_db and clam_db.is_dir() and any(clam_db.glob("*.c[lv]d")))
        or (Path("/var/lib/clamav").is_dir() and any(Path("/var/lib/clamav").glob("*.c[lv]d")))
    )
    from ..workload_state import NEEDS_MIB, fits_in_memory
    # Started without room for its signatures it would be stopped again at once and the other engines would never get their turn.
    clam_left_out = bool(background and valid_paths and shutil.which("clamscan") and has_clam_db
                         and not fits_in_memory(NEEDS_MIB["clamscan"], background=True))
    if valid_paths and shutil.which("clamscan") and has_clam_db and not clam_left_out:
        # Smaller batches in background mode keep clamscan responsive to sudden game starts.
        batch_size = 64 if background else 400
        for i in range(0, len(valid_paths), batch_size):
            if _STOP:
                break
            load_state = assess_system_load_and_thermals()
            if background and load_state.get("defer_heavy"):
                deferred = True
                deferred_reason = str(load_state.get("defer_reason_tr") or "Oyun veya yüksek sistem yükü")
                break
            delay_s = float(load_state.get("throttle_delay_s") or 0.0)
            if delay_s > 0.0:
                time.sleep(min(0.5, delay_s * 2.0))
                throttled_ms += int(min(0.5, delay_s * 2.0) * 1000)
            batch = valid_paths[i:i + batch_size]
            _emit({
                "type": "progress",
                "scanned": i,
                "total": total,
                "current": f"ClamAV imza motoru ({min(i + len(batch), len(valid_paths))}/{len(valid_paths)} dosya)…",
            })
            batch_hits, aborted_for_load = _run_clamscan_batch(batch, clam_db, background=background)
            if aborted_for_load:
                deferred = True
                deferred_reason = "Oyun veya yüksek bellek/GPU yükü başladığı için arka plan taraması duraklatıldı"
                break
            clam_hits.update(batch_hits)
        if not deferred:
            engines_used.append("clamscan")

    if deferred:
        _emit({
            "type": "deferred",
            "scanned": scanned,
            "total": total,
            "engines_used": engines_used,
            "findings": findings,
            "clean_paths": clean_paths,
            "throttled_ms": throttled_ms,
            "deferred_reason_tr": deferred_reason,
        })
        return 0

    last_progress_ts = 0.0
    last_thermal_ts = 0.0
    cur_throttle_s = 0.0
    for idx, raw in enumerate(file_paths):
        if _STOP:
            _emit({
                "type": "cancelled",
                "scanned": scanned,
                "total": total,
                "engines_used": engines_used,
                "findings": findings,
                "clean_paths": clean_paths,
                "throttled_ms": throttled_ms,
            })
            return 0
        now = time.monotonic()
        if idx % 20 == 0 or (now - last_thermal_ts) >= 1.5:
            last_thermal_ts = now
            load_state = assess_system_load_and_thermals()
            if background and load_state.get("defer_heavy"):
                _emit({
                    "type": "deferred",
                    "scanned": scanned,
                    "total": total,
                    "engines_used": engines_used,
                    "findings": findings,
                    "clean_paths": clean_paths,
                    "throttled_ms": throttled_ms,
                    "deferred_reason_tr": str(load_state.get("defer_reason_tr") or "Oyun veya yüksek sistem yükü"),
                })
                return 0
            cur_throttle_s = float(load_state.get("throttle_delay_s") or 0.0)
        if cur_throttle_s > 0.0:
            time.sleep(cur_throttle_s)
            throttled_ms += int(cur_throttle_s * 1000)

        p = Path(raw)
        scanned += 1
        now = time.monotonic()
        if idx == 0 or idx == total - 1 or (now - last_progress_ts) >= 0.15:
            last_progress_ts = now
            _emit({"type": "progress", "scanned": scanned, "total": total, "current": p.name})

        # 1. ClamAV confirmed match
        if str(p) in clam_hits:
            sig = clam_hits[str(p)]
            is_eicar = "eicar" in sig.casefold()
            findings.append({
                "id": f"clam-{hashlib.sha256(str(p).encode()).hexdigest()[:10]}",
                "rule_id": "malware_eicar_test" if is_eicar else "malware_clamav_match",
                "domain": "security",
                "severity": "critical",
                "finding_class": "confirmed",
                "component": "ClamAV Tarama Motoru",
                "title_tr": f"EICAR güvenlik testi dosyası saptandı: {p.name}" if is_eicar else f"Zararlı dosya saptandı (ClamAV): {p.name}",
                "measurements_tr": f"ClamAV '{p.name}' dosyasında '{sig}' imzasını eşleştirdi.",
                "possible_cause_tr": "ClamAV antivirüs imza veritabanıyla birebir eşleşme saptandı.",
                "recommended_action_tr": "Dosyayı açmadan karantinaya alın veya Yaver ile inceleyin.",
                "confidence": "yüksek",
                "immediate_action_needed": True,
                "evidence": {
                    "path": str(p), "target": str(p), "target_name": p.name, "target_dir": str(p.parent),
                    "threat_name": sig, "source": "clamav", "context": context, "is_eicar": is_eicar, "quarantinable": True,
                },
            })
            continue

        # 2. Native IOC + EICAR + heuristic scan
        hit = scan_single_file(p, feed_manager=fm, context=context)
        if hit is not None:
            findings.append(hit)
            continue

        # 3. YARA-X native Rust scan (thousands of real YARA-Forge Core malware rules!)
        yara_matched = False
        if yara_scanner is not None:
            try:
                fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
                try:
                    st = os.fstat(fd)
                    if stat.S_ISREG(st.st_mode) and 0 < st.st_size <= 24 * 1024 * 1024:
                        with os.fdopen(fd, "rb") as fh:
                            fd = -1
                            raw_bytes = fh.read()
                        res = yara_scanner.scan(raw_bytes)
                        matches = [r.identifier for r in res.matching_rules]
                        if matches:
                            yara_matched = True
                            top_rule = matches[0]
                            is_eicar = "eicar" in top_rule.casefold()
                            # Distinguish confirmed high-confidence malware signatures vs generic/heuristic YARA rules
                            is_generic = any(tok in top_rule.casefold() for tok in ("gen_", "generic", "susp_", "heur_", "pua_", "hacktool"))
                            findings.append({
                                "id": f"yrx-{hashlib.sha256(str(p).encode()).hexdigest()[:10]}",
                                "rule_id": "malware_eicar_test" if is_eicar else "malware_yarax_match",
                                "domain": "security",
                                "severity": "critical" if (is_eicar or not is_generic) else "high",
                                "finding_class": "confirmed" if (is_eicar or not is_generic) else "suspected",
                                "component": "YARA-X Tarama Motoru",
                                "title_tr": (
                                    f"EICAR güvenlik testi dosyası saptandı: {p.name}"
                                    if is_eicar else
                                    f"{'Zararlı imza eşleşti' if not is_generic else 'Şüpheli YARA-X kuralı eşleşti'}: {p.name}"
                                ),
                                "measurements_tr": f"YARA-X motoru '{p.name}' dosyasında '{top_rule}' kuralını eşleştirdi.",
                                "possible_cause_tr": (
                                    "Standart EICAR test imzası eşleşti (zararsız doğrulama dosyası)."
                                    if is_eicar else
                                    f"YARA-X kural eşleşmesi ({', '.join(matches[:3])})."
                                ),
                                "recommended_action_tr": "Dosyayı açmadan karantinaya alın veya Yaver ile inceleyin.",
                                "confidence": "yüksek" if (is_eicar or not is_generic) else "orta",
                                "immediate_action_needed": is_eicar or not is_generic,
                                "evidence": {
                                    "path": str(p), "target": str(p), "target_name": p.name, "target_dir": str(p.parent),
                                    "threat_name": top_rule, "yara_rules": matches[:8],
                                    "sha256": hashlib.sha256(raw_bytes).hexdigest(),
                                    "size_bytes": len(raw_bytes),
                                    "source": "yara-x", "context": context, "is_eicar": is_eicar, "quarantinable": True,
                                },
                            })
                finally:
                    if fd >= 0:
                        os.close(fd)
            except OSError:
                pass
        if not yara_matched and not clam_left_out:  # what ClamAV has not seen is not remembered as clean
            clean_paths.append(str(p))

    _emit({
        "type": "done",
        "clam_left_out": clam_left_out,
        "scanned": scanned,
        "total": total,
        "engines_used": engines_used,
        "findings": findings,
        "clean_paths": clean_paths,
        "throttled_ms": throttled_ms,
    })
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Yaver Guardian on-demand scan worker")
    parser.add_argument("--compile-yara", nargs=2, metavar=("SRC_YAR", "OUT_YRX"))
    parser.add_argument("--scan-manifest", type=Path)
    parser.add_argument("--feed-dir", type=Path)
    parser.add_argument("--clam-db", type=Path)
    parser.add_argument("--context", default="scan")
    parser.add_argument("--background", action="store_true")
    args = parser.parse_args(argv)

    if args.compile_yara:
        try:
            res = compile_yara_file(Path(args.compile_yara[0]), Path(args.compile_yara[1]))
            _emit(res)
            return 0
        except Exception as exc:
            _emit({"ok": False, "error": str(exc)})
            return 1

    if args.scan_manifest:
        paths = json.loads(args.scan_manifest.read_text(encoding="utf-8"))
        return _scan_files_worker(
            [str(p) for p in paths],
            feed_dir=args.feed_dir,
            clam_db=args.clam_db,
            context=str(args.context or "scan"),
            background=bool(args.background),
        )
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
