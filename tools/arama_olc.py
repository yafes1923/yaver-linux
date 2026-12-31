#!/usr/bin/env python3
"""Anahtarsız web arama sağlayıcılarını 10 Türkçe sorguyla ölçen küçük betik.

Yalnızca anahtarsız kamusal kaynakları (`network.public_search`) kullanır;
ücretli API çağırmaz, API anahtarı okumaz ve toplam çalışma süresi 60 sn ile sınırlıdır.

Kullanım:
    python3 tools/arama_olc.py
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import threading
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from yaver_linux.network import public_search

TOTAL_BUDGET_SECONDS = 60.0
PER_QUERY_TIMEOUT = 5.0

QUERIES: list[tuple[str, str, bool]] = [
    ("Ankara hava durumu bugün", "web", True),
    ("Türkiye son dakika haberleri", "news", True),
    ("dolar euro fiyatı bugün", "web", True),
    ("CachyOS son sürüm yenilikleri", "web", False),
    ("Arch Linux pacman kilit sorunu", "web", False),
    ("KDE Plasma 6 GitHub açık kaynak", "web", False),
    ("Steam ücretsiz oyun kampanyası", "web", True),
    ("Python nedir özellikleri", "web", False),
    ("Btrfs nedir snapshot kullanımı", "web", False),
    ("PipeWire ses ayarı Linux", "web", False),
]


def main() -> int:
    orig_get = public_search._http_get_bytes
    counter_lock = threading.Lock()
    req_count = 0
    first_result_ms: list[float] = []
    t_start = time.monotonic()

    def counted_get(url: str, *, timeout: float = 6.0, max_bytes: int = 384_000, accept: str = "*/*") -> bytes:
        nonlocal req_count
        with counter_lock:
            req_count += 1
        return orig_get(url, timeout=min(timeout, PER_QUERY_TIMEOUT), max_bytes=max_bytes, accept=accept)

    public_search._http_get_bytes = counted_get
    rows = []
    try:
        for idx, (query, kind, recent) in enumerate(QUERIES, 1):
            remaining = TOTAL_BUDGET_SECONDS - (time.monotonic() - t_start)
            if remaining <= 1.0:
                rows.append({
                    "sira": idx,
                    "sorgu": query,
                    "basarili": False,
                    "sonuc_sayisi": 0,
                    "istek_sayisi": 0,
                    "ilk_sonuc_ms": None,
                    "hata": "toplam_sure_siniri_asildi",
                })
                continue

            before_reqs = req_count
            q_start = time.monotonic()
            error = ""
            hits = []
            try:
                hits = public_search.search_public_web(
                    query,
                    language="tr",
                    kind=kind,
                    recent=recent,
                    limit=6,
                    timeout=min(PER_QUERY_TIMEOUT, max(1.0, remaining - 0.5)),
                )
            except Exception as exc:
                error = type(exc).__name__

            elapsed_ms = round((time.monotonic() - q_start) * 1000.0, 1)
            used_reqs = req_count - before_reqs
            ok = bool(hits)
            if ok:
                first_result_ms.append(elapsed_ms)
            rows.append({
                "sira": idx,
                "sorgu": query,
                "tur": kind,
                "basarili": ok,
                "sonuc_sayisi": len(hits),
                "istek_sayisi": used_reqs,
                "ilk_sonuc_ms": elapsed_ms if ok else None,
                "sure_ms": elapsed_ms,
                "hata": error,
            })
    finally:
        public_search._http_get_bytes = orig_get

    total_ms = round((time.monotonic() - t_start) * 1000.0, 1)
    ok_count = sum(1 for r in rows if r["basarili"])
    avg_first_ms = round(sum(first_result_ms) / len(first_result_ms), 1) if first_result_ms else None
    summary = {
        "sorgu_sayisi": len(QUERIES),
        "basarili_sorgu": ok_count,
        "basari_orani": round(ok_count / len(QUERIES), 2),
        "toplam_istek_sayisi": req_count,
        "ortalama_ilk_sonuc_ms": avg_first_ms,
        "toplam_sure_ms": total_ms,
        "sonuclar": rows,
    }
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
