"""Isolated JSON worker for Google Cloud Chirp 3 HD TTS & voice discovery.

Reads credentials directly from OS Secret Service (KWallet/secret-tool) inside the worker
so API keys NEVER traverse IPC pipes, preferences.json, argv, or logs.
Supports streaming clause-by-clause output (`chunk: True`) for low first-audio latency
and immediate cancellation.
"""
from __future__ import annotations
from ..paths import project_root as _yaver_root

import base64
import json
import os
from pathlib import Path
import queue
import sys
import threading

from .chirp3 import (
    CHIRP3_DEFAULT_MONTHLY_LIMIT_CHARS,
    CHIRP3_DEFAULT_VOICE,
    Chirp3Error,
    Chirp3QuotaExceededError,
    Chirp3QuotaStore,
    GoogleChirp3TTSClient,
    sanitize_chirp3_voice_id,
)


def _default_quota_db_path() -> Path:
    iso = os.environ.get("YAVER_ISOLATED_PROFILE", "").strip()
    if iso:
        return Path(iso).resolve() / "chirp3-usage.sqlite3"
    project = _yaver_root()
    return project / ".runtime" / "chirp3-usage.sqlite3"


def main() -> None:
    req_q: queue.Queue[str | None] = queue.Queue(maxsize=8)
    active_cancel = threading.Event()
    active_id = {"value": 0}
    lock = threading.Lock()

    def _reader() -> None:
        try:
            for line in sys.stdin:
                try:
                    peek = json.loads(line)
                    if isinstance(peek, dict) and peek.get("op") == "cancel":
                        with lock:
                            if not peek.get("id") or peek.get("id") == active_id["value"]:
                                active_cancel.set()
                        continue
                except Exception:
                    pass
                req_q.put(line)
        finally:
            req_q.put(None)

    threading.Thread(target=_reader, daemon=True, name="yaver-chirp3-stdin").start()

    while True:
        line = req_q.get()
        if line is None:
            break
        req_id = 0
        try:
            data = json.loads(line)
            if not isinstance(data, dict):
                continue
            req_id = int(data.get("id") or 0)
            op = str(data.get("op") or "")
            db_path = Path(str(data.get("quotaDb") or _default_quota_db_path()))
            limit = int(data.get("monthlyLimit") or CHIRP3_DEFAULT_MONTHLY_LIMIT_CHARS)
            allow_paid = bool(data.get("allowPaidOverage", False))
            store = Chirp3QuotaStore(db_path)

            with lock:
                active_id["value"] = req_id
                active_cancel.clear()

            if op == "usage":
                out = {"id": req_id, "usage": store.get_usage(monthly_limit=limit)}
            elif op == "voices":
                client = GoogleChirp3TTSClient(store, monthly_limit=limit, allow_paid_overage=allow_paid)
                voices = client.discover_turkish_male_voices()
                out = {"id": req_id, "voices": voices, "usage": store.get_usage(monthly_limit=limit)}
            elif op == "tts":
                voice = sanitize_chirp3_voice_id(str(data.get("voice") or CHIRP3_DEFAULT_VOICE))
                speed = float(data.get("speed") or 1.0)
                text = str(data.get("text") or "")
                client = GoogleChirp3TTSClient(store, monthly_limit=limit, allow_paid_overage=allow_paid)
                pcm, sr = client.synthesize(
                    text,
                    voice_id=voice,
                    speaking_rate=speed,
                    cancel_event=active_cancel,
                )
                if active_cancel.is_set():
                    out = {"id": req_id, "cancelled": True}
                else:
                    out = {
                        "id": req_id,
                        "engine": "chirp3",
                        "voice": voice,
                        "pcm": base64.b64encode(pcm).decode("ascii"),
                        "sampleRate": sr,
                        "usage": store.get_usage(monthly_limit=limit),
                    }
            else:
                out = {"id": req_id, "error": "Bilinmeyen Chirp 3 işlemi."}
        except Chirp3QuotaExceededError as exc:
            out = {"id": req_id, "error": str(exc), "quotaExceeded": True}
        except Chirp3Error as exc:
            out = {"id": req_id, "error": str(exc)}
        except Exception as exc:
            out = {"id": req_id, "error": f"Google Chirp 3 HD beklenmedik hata: {type(exc).__name__}"}
        print(json.dumps(out, ensure_ascii=False), flush=True)


if __name__ == "__main__":
    main()
