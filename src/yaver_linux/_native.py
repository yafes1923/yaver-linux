"""Optional native Rust accelerator (`libyaver_core.so`) with seamless pure-Python fallback.

Design invariants:
- Setting `YAVER_DISABLE_RUST=1` disables the native library immediately so Python fallback
  is always verifiable and usable as a rollback path.
- Every heap-allocated string returned by Rust is freed via `yaver_free_str` inside a `finally`
  block (no FFI leaks).
- Zero external Python dependencies (stdlib `ctypes` only; ABI-independent across Python 3.12+).
"""
from __future__ import annotations

import ctypes
import json
import os
import platform
from pathlib import Path
from typing import Any, Callable, Sequence

_LOADED = False
_LIB: ctypes.CDLL | None = None
_VERSION: str = ""
_LOAD_ERROR: str = ""
_ASK_PYTHON = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_size_t)


def _candidate_lib_path() -> Path:
    return Path(__file__).resolve().parent / "_native" / platform.machine() / "libyaver_core.so"


def _load() -> ctypes.CDLL | None:
    global _LOADED, _LIB, _VERSION, _LOAD_ERROR
    if _LOADED:
        return _LIB
    _LOADED = True
    if os.environ.get("YAVER_DISABLE_RUST", "").strip().lower() in ("1", "true", "yes", "on"):
        _LOAD_ERROR = "disabled_by_env"
        return None
    lib_path = _candidate_lib_path()
    if not lib_path.is_file():
        _LOAD_ERROR = "library_missing"
        return None
    try:
        lib = ctypes.CDLL(str(lib_path))
        c_void_p = ctypes.c_void_p
        c_char_p = ctypes.c_char_p
        c_size_t = ctypes.c_size_t
        c_int = ctypes.c_int
        c_uint32 = ctypes.c_uint32
        c_uint64 = ctypes.c_uint64
        c_double = ctypes.c_double

        lib.yaver_core_version.argtypes = []
        lib.yaver_core_version.restype = c_char_p

        lib.yaver_free_str.argtypes = [c_void_p]
        lib.yaver_free_str.restype = None

        # Typo
        lib.yaver_damerau_levenshtein.argtypes = [c_char_p, c_size_t, c_char_p, c_size_t, c_int]
        lib.yaver_damerau_levenshtein.restype = c_int

        lib.yaver_fold_tr.argtypes = [c_char_p, c_size_t]
        lib.yaver_fold_tr.restype = c_void_p

        lib.yaver_effective_distance_json.argtypes = [c_char_p, c_size_t, c_char_p, c_size_t]
        lib.yaver_effective_distance_json.restype = c_void_p

        # SSRF
        lib.yaver_ssrf_inspect_host.argtypes = [c_char_p, c_size_t]
        lib.yaver_ssrf_inspect_host.restype = c_void_p

        lib.yaver_ssrf_classify_host.argtypes = [c_char_p, c_size_t, c_void_p]
        lib.yaver_ssrf_classify_host.restype = c_uint32

        # Sensitive text
        lib.yaver_sensitive_fast_mask.argtypes = [c_char_p, c_size_t]
        lib.yaver_sensitive_fast_mask.restype = c_uint32

        lib.yaver_luhn_valid.argtypes = [c_char_p, c_size_t]
        lib.yaver_luhn_valid.restype = c_int

        lib.yaver_tckn_valid.argtypes = [c_char_p, c_size_t]
        lib.yaver_tckn_valid.restype = c_int

        lib.yaver_mask_personal.argtypes = [c_char_p, c_size_t]
        lib.yaver_mask_personal.restype = c_void_p

        # Proc / sysfs telemetry
        lib.yaver_scan_proc_workloads.argtypes = []
        lib.yaver_scan_proc_workloads.restype = c_void_p

        lib.yaver_read_hwmon_sensors.argtypes = [c_char_p, c_size_t]
        lib.yaver_read_hwmon_sensors.restype = c_void_p

        lib.yaver_read_gpu_busy.argtypes = [c_char_p, c_size_t]
        lib.yaver_read_gpu_busy.restype = c_int

        lib.yaver_read_mem_pressure.argtypes = []
        lib.yaver_read_mem_pressure.restype = c_void_p

        # File scan
        lib.yaver_inspect_file.argtypes = [c_char_p, c_size_t]
        lib.yaver_inspect_file.restype = c_void_p

        lib.yaver_inspect_file_ex.argtypes = [c_char_p, c_size_t, c_int, c_int, c_uint64]
        lib.yaver_inspect_file_ex.restype = c_void_p

        lib.yaver_inspect_bytes.argtypes = [c_void_p, c_size_t, c_int, c_int]
        lib.yaver_inspect_bytes.restype = c_void_p

        lib.yaver_shannon_entropy.argtypes = [c_void_p, c_size_t]
        lib.yaver_shannon_entropy.restype = c_double

        # File search & Turkish text
        lib.yaver_find_names.argtypes = [c_char_p, c_size_t, _ASK_PYTHON]
        lib.yaver_find_names.restype = c_void_p

        lib.yaver_words_in_text.argtypes = [c_char_p, c_size_t, c_char_p, c_size_t]
        lib.yaver_words_in_text.restype = c_int

        lib.yaver_tr_tokens.argtypes = [c_char_p, c_size_t]
        lib.yaver_tr_tokens.restype = c_void_p

        # Path guard
        lib.yaver_path_is_credential.argtypes = [c_char_p, c_size_t]
        lib.yaver_path_is_credential.restype = c_int

        lib.yaver_path_check_trusted.argtypes = [c_char_p, c_size_t, c_char_p, c_size_t, c_int, c_int, c_int]
        lib.yaver_path_check_trusted.restype = c_void_p

        lib.yaver_path_check_boundary.argtypes = [c_char_p, c_size_t, c_char_p, c_size_t]
        lib.yaver_path_check_boundary.restype = c_void_p

        # Audit ring & ALPM log
        lib.yaver_audit_append_jsonl.argtypes = [c_char_p, c_size_t, c_char_p, c_size_t, c_size_t, c_int]
        lib.yaver_audit_append_jsonl.restype = c_void_p

        lib.yaver_audit_verify_chain.argtypes = [c_char_p, c_size_t]
        lib.yaver_audit_verify_chain.restype = c_void_p

        lib.yaver_audit_parse_alpm_log.argtypes = [c_void_p, c_size_t]
        lib.yaver_audit_parse_alpm_log.restype = c_void_p

        lib.yaver_audit_mask_mac.argtypes = [c_char_p, c_size_t]
        lib.yaver_audit_mask_mac.restype = c_void_p

        lib.yaver_audit_strip_ansi_ctrl.argtypes = [c_char_p, c_size_t]
        lib.yaver_audit_strip_ansi_ctrl.restype = c_void_p

        # Screen ops
        lib.yaver_screen_changed_regions.argtypes = [
            c_void_p, c_size_t, c_void_p, c_size_t, c_size_t, c_size_t,
            c_char_p, c_size_t, c_double, c_size_t,
        ]
        lib.yaver_screen_changed_regions.restype = c_void_p

        lib.yaver_screen_same_place.argtypes = [
            c_void_p, c_size_t, c_void_p, c_size_t, c_size_t, c_size_t,
            c_int, c_int, c_int, c_int,
        ]
        lib.yaver_screen_same_place.restype = c_int

        lib.yaver_screen_scrolled_by.argtypes = [
            c_void_p, c_size_t, c_void_p, c_size_t, c_size_t, c_size_t,
        ]
        lib.yaver_screen_scrolled_by.restype = c_int

        lib.yaver_screen_rgb_different.argtypes = [c_void_p, c_size_t, c_void_p, c_size_t]
        lib.yaver_screen_rgb_different.restype = c_int

        lib.yaver_screen_find_patch.argtypes = [
            c_void_p, c_size_t, c_size_t, c_size_t,
            c_void_p, c_size_t, c_size_t, c_size_t,
            c_void_p, c_void_p, c_void_p,
        ]
        lib.yaver_screen_find_patch.restype = c_int

        lib.yaver_screen_area_new.argtypes = [c_void_p, c_size_t, c_size_t, c_size_t]
        lib.yaver_screen_area_new.restype = c_void_p

        lib.yaver_screen_area_best.argtypes = [
            c_void_p, c_void_p, c_size_t, c_size_t, c_size_t,
            c_void_p, c_void_p, c_void_p,
        ]
        lib.yaver_screen_area_best.restype = c_int

        lib.yaver_screen_area_free.argtypes = [c_void_p]
        lib.yaver_screen_area_free.restype = None

        lib.yaver_screen_area_best_batch.argtypes = [
            c_void_p, c_size_t, c_void_p, c_void_p, c_void_p, c_void_p,
            c_void_p, c_void_p, c_void_p,
        ]
        lib.yaver_screen_area_best_batch.restype = c_int

        # Text guard
        lib.yaver_text_detect_injection.argtypes = [c_char_p, c_size_t]
        lib.yaver_text_detect_injection.restype = c_int

        lib.yaver_text_prescan_injection.argtypes = [c_char_p, c_size_t]
        lib.yaver_text_prescan_injection.restype = c_int

        lib.yaver_text_is_secret_payload.argtypes = [c_char_p, c_size_t]
        lib.yaver_text_is_secret_payload.restype = c_int

        ver = lib.yaver_core_version()
        _VERSION = ver.decode("utf-8", errors="replace") if ver else "unknown"
        _LIB = lib
    except Exception as exc:
        _LOAD_ERROR = str(exc)
        _LIB = None
    return _LIB


def reset_loader() -> None:
    """Reset cached loader state (used by tests toggling YAVER_DISABLE_RUST)."""
    global _LOADED, _LIB, _VERSION, _LOAD_ERROR
    _LOADED = False
    _LIB = None
    _VERSION = ""
    _LOAD_ERROR = ""


def is_available() -> bool:
    return _load() is not None


def status() -> dict[str, Any]:
    lib = _load()
    return {
        "available": lib is not None,
        "version": _VERSION,
        "path": str(_candidate_lib_path()),
        "error": _LOAD_ERROR,
    }


def _take_str(lib: ctypes.CDLL, ptr: int | None) -> str | None:
    if not ptr:
        return None
    try:
        raw = ctypes.cast(ptr, ctypes.c_char_p).value
        return raw.decode("utf-8", errors="replace") if raw is not None else ""
    finally:
        lib.yaver_free_str(ptr)


def _contig_u8_ptr(arr: Any) -> tuple[tuple[int, int, int, int], Any] | None:
    """Return `((ptr_arg, byte_len, height, width), keepalive_arr)` for a 2D uint8 NumPy array without copying when contiguous."""
    if not hasattr(arr, "shape") or len(arr.shape) != 2:
        return None
    h, w = int(arr.shape[0]), int(arr.shape[1])
    if h <= 0 or w <= 0:
        return ((0, 0, h, w), arr)
    if not arr.flags["C_CONTIGUOUS"] or str(arr.dtype) != "uint8":
        import numpy as np
        arr = np.ascontiguousarray(arr, dtype=np.uint8)
    # Keep `arr` alive via caller if needed; returning `arr` as well avoids GC before C call.
    return ((int(arr.ctypes.data), int(arr.nbytes), h, w), arr)


def _contig_f32_ptr(arr: Any) -> tuple[tuple[int, int, int, int], Any] | None:
    """Return `((ptr_arg, elem_len, height, width), keepalive_arr)` for a 2D float32 NumPy array."""
    if not hasattr(arr, "shape") or len(arr.shape) != 2:
        return None
    h, w = int(arr.shape[0]), int(arr.shape[1])
    if h <= 0 or w <= 0:
        return ((0, 0, h, w), arr)
    if not arr.flags["C_CONTIGUOUS"] or str(arr.dtype) != "float32":
        import numpy as np
        arr = np.ascontiguousarray(arr, dtype=np.float32)
    return ((int(arr.ctypes.data), int(arr.size), h, w), arr)


# ---- Typo wrappers ----

def damerau_levenshtein(a: str, b: str, limit: int | None = None) -> int | None:
    lib = _load()
    if lib is None:
        return None
    ab = a.encode("utf-8")
    bb = b.encode("utf-8")
    lim = -1 if limit is None else int(limit)
    return int(lib.yaver_damerau_levenshtein(ab, len(ab), bb, len(bb), lim))


def fold_tr(text: str) -> str | None:
    lib = _load()
    if lib is None:
        return None
    raw = text.encode("utf-8")
    return _take_str(lib, lib.yaver_fold_tr(raw, len(raw)))


def effective_distance(q_forms: set[str] | list[str], a_forms: set[str] | list[str]) -> tuple[int, int, int] | None:
    lib = _load()
    if lib is None:
        return None
    qb = json.dumps(list(q_forms), ensure_ascii=False).encode("utf-8")
    ab = json.dumps(list(a_forms), ensure_ascii=False).encode("utf-8")
    res = _take_str(lib, lib.yaver_effective_distance_json(qb, len(qb), ab, len(ab)))
    if not res:
        return None
    arr = json.loads(res)
    return (int(arr[0]), int(arr[1]), int(arr[2]))


# ---- SSRF wrappers ----

def ssrf_inspect_host(host: str) -> dict[str, Any] | None:
    lib = _load()
    if lib is None:
        return None
    hb = host.encode("utf-8")
    res = _take_str(lib, lib.yaver_ssrf_inspect_host(hb, len(hb)))
    return json.loads(res) if res else None


def ssrf_classify_host(host: str) -> tuple[bytes | None, bool, bool, bool, bool] | None:
    """Zero-JSON packed host classification: `(ip_bytes_4_or_16_or_None, is_v6, obfuscated, blocked, metadata)`."""
    lib = _load()
    if lib is None:
        return None
    hb = host.encode("utf-8")
    buf = (ctypes.c_ubyte * 16)()
    flags = int(lib.yaver_ssrf_classify_host(hb, len(hb), buf))
    has_ip = bool(flags & 1)
    is_v6 = bool(flags & 2)
    obfuscated = bool(flags & 4)
    blocked = bool(flags & 8)
    metadata = bool(flags & 16)
    if not has_ip:
        return (None, False, False, False, metadata)
    raw = bytes(buf[:16] if is_v6 else buf[:4])
    return (raw, is_v6, obfuscated, blocked, metadata)


# ---- Sensitive text wrappers ----

BIT_PEM = 1 << 0
BIT_URL_LOGIN = 1 << 1
BIT_TOKEN = 1 << 2
BIT_STRUCTURED_SECRET = 1 << 3
BIT_CARD = 1 << 4
BIT_PERSONAL = 1 << 5


def sensitive_fast_mask(text: str) -> int | None:
    lib = _load()
    if lib is None:
        return None
    tb = text.encode("utf-8")
    return int(lib.yaver_sensitive_fast_mask(tb, len(tb)))


def luhn_valid_card(digits: str) -> bool | None:
    lib = _load()
    if lib is None:
        return None
    db = digits.encode("utf-8")
    return bool(lib.yaver_luhn_valid(db, len(db)))


def tckn_valid(digits: str) -> bool | None:
    lib = _load()
    if lib is None:
        return None
    db = digits.encode("utf-8")
    return bool(lib.yaver_tckn_valid(db, len(db)))


def mask_personal(text: str) -> str | None:
    lib = _load()
    if lib is None:
        return None
    tb = text.encode("utf-8")
    return _take_str(lib, lib.yaver_mask_personal(tb, len(tb)))


# ---- Proc / Sysfs telemetry wrappers ----

def scan_proc_workloads() -> tuple[list[str], list[str]] | None:
    lib = _load()
    if lib is None:
        return None
    res = _take_str(lib, lib.yaver_scan_proc_workloads())
    if not res:
        return None
    data = json.loads(res)
    return list(data.get("games") or []), list(data.get("heavy") or [])


def read_hwmon_sensors(sysroot: str = "/sys") -> tuple[list[dict[str, Any]], list[dict[str, Any]]] | None:
    lib = _load()
    if lib is None:
        return None
    sb = sysroot.encode("utf-8")
    res = _take_str(lib, lib.yaver_read_hwmon_sensors(sb, len(sb)))
    if not res:
        return None
    data = json.loads(res)
    return list(data.get("temperatures") or []), list(data.get("fans") or [])


def read_gpu_busy_percent(sysroot: str = "/sys") -> int | None:
    lib = _load()
    if lib is None:
        return None
    sb = sysroot.encode("utf-8")
    return int(lib.yaver_read_gpu_busy(sb, len(sb)))


def read_mem_pressure() -> dict[str, Any] | None:
    lib = _load()
    if lib is None:
        return None
    res = _take_str(lib, lib.yaver_read_mem_pressure())
    return json.loads(res) if res else None


# ---- Guardian fast file inspection wrappers ----

def inspect_file(
    path: str | Path,
    *,
    compute_sha256: bool = True,
    compute_entropy: bool = True,
    max_bytes: int = 0,
) -> dict[str, Any] | None:
    lib = _load()
    if lib is None:
        return None
    pb = str(path).encode("utf-8")
    if compute_sha256 and compute_entropy and max_bytes == 0:
        res = _take_str(lib, lib.yaver_inspect_file(pb, len(pb)))
    else:
        res = _take_str(
            lib,
            lib.yaver_inspect_file_ex(
                pb,
                len(pb),
                1 if compute_sha256 else 0,
                1 if compute_entropy else 0,
                max(0, int(max_bytes)),
            ),
        )
    return json.loads(res) if res else None


def inspect_bytes(
    data: bytes | bytearray,
    *,
    compute_sha256: bool = True,
    compute_entropy: bool = False,
) -> dict[str, Any] | None:
    lib = _load()
    if lib is None:
        return None
    raw = bytes(data) if not isinstance(data, bytes) else data
    res = _take_str(
        lib,
        lib.yaver_inspect_bytes(
            raw,
            len(raw),
            1 if compute_sha256 else 0,
            1 if compute_entropy else 0,
        ),
    )
    return json.loads(res) if res else None


def shannon_entropy(data: bytes | bytearray) -> float | None:
    lib = _load()
    if lib is None:
        return None
    raw = bytes(data) if not isinstance(data, bytes) else data
    return float(lib.yaver_shannon_entropy(raw, len(raw)))


# ---- File search & Turkish text wrappers ----

def find_names(
    base: str,
    needle: str,
    words: Sequence[str],
    *,
    limit: int,
    max_entries: int,
    seconds: float,
    bulky: Sequence[str] | frozenset[str],
    rank: Callable[[str], int],
    cancelled: Callable[[], bool],
) -> dict[str, Any] | None:
    """Walk `base` without holding the GIL. `rank` is asked only about names Rust cannot fold exactly as Python does."""
    lib = _load()
    if lib is None:
        return None

    def ask(name: int | None, length: int) -> int:
        return int(cancelled()) if not name else rank(os.fsdecode(ctypes.string_at(name, length)))

    request = json.dumps({"base": base, "needle": needle, "words": list(words), "limit": limit,
                          "max_entries": max_entries, "seconds": seconds, "bulky": list(bulky)}).encode("ascii")
    res = _take_str(lib, lib.yaver_find_names(request, len(request), _ASK_PYTHON(ask)))
    return json.loads(res) if res else None


def words_in_text(raw: bytes, words: Sequence[str]) -> list[bool] | None:
    """Which folded words `raw` holds after `search_text`'s folding; None when Python has to look itself."""
    lib = _load()
    if lib is None:
        return None
    wb = json.dumps(list(words)).encode("ascii")
    bits = int(lib.yaver_words_in_text(raw, len(raw), wb, len(wb)))
    return None if bits < 0 else [bool(bits >> i & 1) for i in range(len(words))]


def turkish_tokens(text: str) -> list[str] | None:
    lib = _load()
    if lib is None:
        return None
    raw = text.encode("utf-8", errors="replace")
    joined = _take_str(lib, lib.yaver_tr_tokens(raw, len(raw)))
    return None if joined is None else joined.split()


# ---- Path guard wrappers ----

def is_credential_path(path: str | Path) -> bool | None:
    lib = _load()
    if lib is None:
        return None
    pb = str(path).encode("utf-8")
    return bool(lib.yaver_path_is_credential(pb, len(pb)))


def check_trusted_path(
    path: str | Path,
    allowed_uids: Sequence[int] | set[int],
    *,
    owner_is_zero: bool = True,
    is_dir: bool = False,
    follow_symlinks: bool = True,
) -> dict[str, Any] | None:
    lib = _load()
    if lib is None:
        return None
    pb = str(path).encode("utf-8")
    ub = json.dumps([int(u) for u in allowed_uids]).encode("utf-8")
    res = _take_str(
        lib,
        lib.yaver_path_check_trusted(
            pb,
            len(pb),
            ub,
            len(ub),
            1 if owner_is_zero else 0,
            1 if is_dir else 0,
            1 if follow_symlinks else 0,
        ),
    )
    return json.loads(res) if res else None


def check_path_boundary(candidate: str | Path, boundary: str | Path) -> dict[str, Any] | None:
    lib = _load()
    if lib is None:
        return None
    cb = str(candidate).encode("utf-8")
    bb = str(boundary).encode("utf-8")
    res = _take_str(lib, lib.yaver_path_check_boundary(cb, len(cb), bb, len(bb)))
    return json.loads(res) if res else None


# ---- Audit ring & ALPM log wrappers ----

def audit_append_jsonl(
    path: str | Path,
    entry: dict[str, Any],
    *,
    max_entries: int = 120,
    with_chain: bool = False,
) -> dict[str, Any] | None:
    lib = _load()
    if lib is None:
        return None
    pb = str(path).encode("utf-8")
    eb = json.dumps(entry, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    res = _take_str(
        lib,
        lib.yaver_audit_append_jsonl(pb, len(pb), eb, len(eb), max(1, int(max_entries)), 1 if with_chain else 0),
    )
    return json.loads(res) if res else None


def audit_verify_chain(lines_or_text: Sequence[str] | str) -> dict[str, Any] | None:
    lib = _load()
    if lib is None:
        return None
    if isinstance(lines_or_text, str):
        payload = lines_or_text.encode("utf-8")
    else:
        payload = json.dumps(list(lines_or_text), ensure_ascii=False).encode("utf-8")
    res = _take_str(lib, lib.yaver_audit_verify_chain(payload, len(payload)))
    return json.loads(res) if res else None


def parse_alpm_log(data: bytes | str) -> dict[str, Any] | None:
    lib = _load()
    if lib is None:
        return None
    raw = data.encode("utf-8", errors="replace") if isinstance(data, str) else bytes(data)
    res = _take_str(lib, lib.yaver_audit_parse_alpm_log(raw, len(raw)))
    return json.loads(res) if res else None


def mask_mac_addresses(text: str) -> str | None:
    lib = _load()
    if lib is None:
        return None
    tb = text.encode("utf-8")
    return _take_str(lib, lib.yaver_audit_mask_mac(tb, len(tb)))


def strip_ansi_and_ctrl(text: str) -> str | None:
    lib = _load()
    if lib is None:
        return None
    tb = text.encode("utf-8")
    return _take_str(lib, lib.yaver_audit_strip_ansi_ctrl(tb, len(tb)))


# ---- Screen diff & signature wrappers ----

def screen_changed_regions(
    old: Any,
    new: Any,
    lines: Sequence[tuple[int, int, int, int]],
    *,
    max_share: float = 0.45,
    max_regions: int = 6,
) -> tuple[bool, list[tuple[int, int, int, int]] | None] | None:
    """Return `(True, regions_or_None)` when Rust ran, or `None` when fallback is needed."""
    lib = _load()
    if lib is None:
        return None
    if not hasattr(old, "shape") or not hasattr(new, "shape") or old.shape != new.shape:
        return (True, None)
    if len(old.shape) != 2 or old.size == 0:
        return (True, None)
    c_old = _contig_u8_ptr(old)
    c_new = _contig_u8_ptr(new)
    if c_old is None or c_new is None:
        return None
    (old_ptr, old_len, h, w), _keep_old = c_old
    (new_ptr, new_len, _h2, _w2), _keep_new = c_new
    if h <= 0 or w <= 0:
        return (True, None)
    lb = json.dumps([[int(a), int(b), int(c), int(d)] for a, b, c, d in lines]).encode("utf-8")
    res = _take_str(
        lib,
        lib.yaver_screen_changed_regions(
            old_ptr,
            old_len,
            new_ptr,
            new_len,
            w,
            h,
            lb,
            len(lb),
            float(max_share),
            int(max_regions),
        ),
    )
    if not res:
        return None
    data = json.loads(res)
    mode = data.get("mode")
    if mode == "same":
        return (True, [])
    if mode == "all":
        return (True, None)
    return (True, [tuple(int(x) for x in r) for r in (data.get("regions") or [])])  # type: ignore[misc]


def screen_same_place(old: Any, new: Any, left: int, top: int, right: int, bottom: int) -> bool | None:
    lib = _load()
    if lib is None:
        return None
    if not hasattr(old, "shape") or not hasattr(new, "shape") or old.shape != new.shape:
        return False
    c_old = _contig_u8_ptr(old)
    c_new = _contig_u8_ptr(new)
    if c_old is None or c_new is None:
        return None
    (old_ptr, old_len, h, w), _keep_old = c_old
    (new_ptr, new_len, _h2, _w2), _keep_new = c_new
    if h <= 0 or w <= 0:
        return False
    return bool(
        lib.yaver_screen_same_place(
            old_ptr,
            old_len,
            new_ptr,
            new_len,
            w,
            h,
            int(left),
            int(top),
            int(right),
            int(bottom),
        )
    )


def screen_scrolled_by(old: Any, new: Any) -> int | None:
    lib = _load()
    if lib is None:
        return None
    if not hasattr(old, "shape") or not hasattr(new, "shape") or old.shape != new.shape:
        return 0
    c_old = _contig_u8_ptr(old)
    c_new = _contig_u8_ptr(new)
    if c_old is None or c_new is None:
        return None
    (old_ptr, old_len, h, w), _keep_old = c_old
    (new_ptr, new_len, _h2, _w2), _keep_new = c_new
    if h <= 0 or w <= 0:
        return 0
    return int(lib.yaver_screen_scrolled_by(old_ptr, old_len, new_ptr, new_len, w, h))


def screen_rgb_different(left: bytes, right: bytes) -> bool | None:
    lib = _load()
    if lib is None:
        return None
    if left is None or len(left) != len(right):
        return True
    lb = left if isinstance(left, bytes) else bytes(left)
    rb = right if isinstance(right, bytes) else bytes(right)
    return bool(lib.yaver_screen_rgb_different(lb, len(lb), rb, len(rb)))


def screen_find_patch(hay: Any, part: Any) -> tuple[float, int, int] | None:
    """Zero-mean normalized cross-correlation patch match; returns `(score, x, y)` or `None` for fallback."""
    lib = _load()
    if lib is None:
        return None
    c_hay = _contig_f32_ptr(hay)
    c_part = _contig_f32_ptr(part)
    if c_hay is None or c_part is None:
        return None
    (hay_ptr, hay_len, hh, hw), _keep_hay = c_hay
    (part_ptr, part_len, ph, pw), _keep_part = c_part
    if hh <= 0 or hw <= 0 or ph <= 0 or pw <= 0:
        return (0.0, 0, 0)
    out_score = ctypes.c_double(0.0)
    out_x = ctypes.c_int(0)
    out_y = ctypes.c_int(0)
    ok = int(
        lib.yaver_screen_find_patch(
            hay_ptr,
            hay_len,
            hw,
            hh,
            part_ptr,
            part_len,
            pw,
            ph,
            ctypes.byref(out_score),
            ctypes.byref(out_x),
            ctypes.byref(out_y),
        )
    )
    if ok != 1:
        return None
    return (float(out_score.value), int(out_x.value), int(out_y.value))


def screen_area_new(hay: Any) -> tuple[Any, int] | None:
    """Create a reusable Rust `PatchArea` handle `(free_fn, ptr)` for repeated `best()` queries."""
    lib = _load()
    if lib is None:
        return None
    c_hay = _contig_f32_ptr(hay)
    if c_hay is None:
        return None
    (hay_ptr, hay_len, hh, hw), _keep_hay = c_hay
    if hh <= 0 or hw <= 0:
        return None
    ctx = lib.yaver_screen_area_new(hay_ptr, hay_len, hw, hh)
    if not ctx:
        return None
    return (lib.yaver_screen_area_free, int(ctx))


def screen_area_best(handle: tuple[Any, int] | None, part: Any) -> tuple[float, int, int] | None:
    lib = _load()
    if lib is None or not handle or not handle[1]:
        return None
    c_part = _contig_f32_ptr(part)
    if c_part is None:
        return None
    (part_ptr, part_len, ph, pw), _keep_part = c_part
    if ph <= 0 or pw <= 0:
        return (0.0, 0, 0)
    out_score = ctypes.c_double(0.0)
    out_x = ctypes.c_int(0)
    out_y = ctypes.c_int(0)
    ok = int(
        lib.yaver_screen_area_best(
            int(handle[1]),
            part_ptr,
            part_len,
            pw,
            ph,
            ctypes.byref(out_score),
            ctypes.byref(out_x),
            ctypes.byref(out_y),
        )
    )
    if ok != 1:
        return None
    return (float(out_score.value), int(out_x.value), int(out_y.value))


def screen_area_free(handle: tuple[Any, int] | None) -> None:
    if not handle:
        return
    free_fn, ctx = handle
    if free_fn is not None and ctx:
        try:
            free_fn(int(ctx))
        except Exception:
            pass


def screen_area_best_batch(
    handle: tuple[Any, int] | None,
    parts: Sequence[Any],
) -> list[tuple[float, int, int]] | None:
    lib = _load()
    if lib is None or not handle or not handle[1]:
        return None
    n = len(parts)
    if n == 0:
        return []
    keep: list[Any] = []
    ptrs = (ctypes.c_void_p * n)()
    lens = (ctypes.c_size_t * n)()
    ws = (ctypes.c_size_t * n)()
    hs = (ctypes.c_size_t * n)()
    for i, part in enumerate(parts):
        c_part = _contig_f32_ptr(part)
        if c_part is None:
            return None
        (ptr, length, ph, pw), arr_keep = c_part
        if ph <= 0 or pw <= 0:
            return None
        keep.append(arr_keep)
        ptrs[i] = ptr
        lens[i] = length
        ws[i] = pw
        hs[i] = ph
    out_scores = (ctypes.c_double * n)()
    out_xs = (ctypes.c_int * n)()
    out_ys = (ctypes.c_int * n)()
    ok = int(
        lib.yaver_screen_area_best_batch(
            int(handle[1]),
            n,
            ptrs,
            lens,
            ws,
            hs,
            out_scores,
            out_xs,
            out_ys,
        )
    )
    if ok != 1:
        return None
    return [(float(out_scores[i]), int(out_xs[i]), int(out_ys[i])) for i in range(n)]


# ---- Text guard wrappers ----

def detect_prompt_injection_level(text: str) -> int | None:
    lib = _load()
    if lib is None:
        return None
    tb = text.encode("utf-8", errors="replace")
    return int(lib.yaver_text_detect_injection(tb, len(tb)))


def prescan_prompt_injection(text: str) -> int | None:
    """Return 0 (clean), 1 (medium unicode), 2 (high/critical), or -1 (inconclusive -> run Python)."""
    lib = _load()
    if lib is None:
        return None
    tb = text.encode("utf-8", errors="replace")
    return int(lib.yaver_text_prescan_injection(tb, len(tb)))


def is_actual_secret_payload(text: str) -> bool | None:
    lib = _load()
    if lib is None:
        return None
    tb = text.encode("utf-8", errors="replace")
    return bool(lib.yaver_text_is_secret_payload(tb, len(tb)))
