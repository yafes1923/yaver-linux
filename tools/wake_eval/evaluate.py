"""'Yaver uyan' uyandırma değerlendirmesi: gerçek üretim hattı (Silero kapısı -> kısa patlama -> yerel
faster-whisper doğrulaması -> eşleştirici) ile doğru/yanlış uyandırma oranı ve gecikme.

Kullanım: python tools/wake_eval/evaluate.py <ses_kumesi_dizini> [--modes current,...] [--limit-neg N]
Ses kümesi: tools/wake_eval/gen_pocket_corpus.py çıktısı (+ Piper dfki sesi bu betikte üretilir).
Kişisel veri veya mikrofon kullanmaz; çevrimdışıdır.
"""
from __future__ import annotations

import argparse
import json
import random
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "src"))

import numpy as np  # noqa: E402

from yaver_linux.audio.devices import PcmNormalizer  # noqa: E402
from yaver_linux.audio.providers import FasterWhisperSTT, PiperTTS  # noqa: E402
from yaver_linux.audio.wake_word import WakeWordMonitor, match_wake_phrase  # noqa: E402

BASE = str(ROOT / ".models" / "faster-whisper-base")
PIPER = str(ROOT / ".models" / "tr_TR-dfki-medium.onnx")


def to16k(pcm: bytes, rate: int) -> np.ndarray:
    n = PcmNormalizer(rate, 1, "int16")
    return np.frombuffer(n.convert(pcm) + n.flush(), dtype="<i2").astype(np.float32)


def augment(x: np.ndarray, kind: str, rng: random.Random) -> np.ndarray:
    if kind == "clean":
        return x
    if kind in ("fast", "slow"):
        f = 1.2 if kind == "fast" else 0.85
        idx = np.arange(0, len(x) - 1, f)
        return np.interp(idx, np.arange(len(x)), x)
    if kind == "quiet":
        return x * 0.18
    if kind == "noisy":
        p = float(np.mean(x * x)) or 1.0
        noise = np.random.default_rng(rng.randrange(1 << 30)).normal(0, np.sqrt(p / 10 ** (10 / 10)), len(x))
        return x + noise
    raise ValueError(kind)


def burst_for(x: np.ndarray) -> bytes | None:
    sil = np.zeros(8000, np.float32)
    s = np.clip(np.concatenate([sil, x, sil, sil]), -32768, 32767).astype("<i2").tobytes()
    mon = WakeWordMonitor(sensitivity=0.50, use_silero=True)
    mon.configure(enabled=True)
    for i in range(0, len(s), 1024):
        e = mon.feed_pcm(s[i:i + 1024], playback_active=False)
        if e is not None and e.kind == "verify_burst":
            return e.pcm
    return None


def load_corpus(corpus: Path, phrases: dict) -> list[tuple[str, str, np.ndarray]]:
    rate = int((corpus / "rate.txt").read_text())
    items = []
    for f in sorted(corpus.glob("*.npy")):
        label, voice, idx = f.stem.split("__")
        items.append((label, f"pocket:{voice}:{idx}", to16k(np.load(f).tobytes(), rate)))
    tts = PiperTTS()
    for label, texts in phrases.items():
        for i, t in enumerate(texts):
            pcm, r = tts.synthesize(t, PIPER, speed=1.0)
            items.append((label, f"piper:dfki:{i:03d}", to16k(pcm, r)))
    return items


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("corpus", type=Path)
    ap.add_argument("--out", type=Path, default=None)
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--probe-unbiased", action="store_true", help="also record the unbiased wake decode")
    ap.add_argument("--production", action="store_true", help="measure the production worker path (second pass included)")
    args = ap.parse_args()
    rng = random.Random(args.seed)
    phrases = json.loads((Path(__file__).with_name("phrases.json")).read_text(encoding="utf-8"))
    items = load_corpus(args.corpus, phrases)
    stt = FasterWhisperSTT()
    stt.load(BASE, max_threads=2)
    rows = []
    for label, src, x in items:
        kinds = ("clean", "fast", "slow", "quiet", "noisy") if label == "pos" else ("clean", "noisy")
        for kind in kinds:
            pcm = burst_for(augment(x, kind, rng))
            text, ms, matched = "", 0.0, False
            if pcm is not None:
                t0 = time.perf_counter()
                if args.production:
                    from yaver_linux.audio.worker import stt_request
                    import base64
                    res = stt_request(stt, {"op": "stt", "model": str(BASE), "language": "tr", "wake": True,
                                            "pcm": base64.b64encode(pcm).decode()})
                    text = res["text"]
                    ms = (time.perf_counter() - t0) * 1000
                    matched = match_wake_phrase(text)[0] and not res.get("wakeRejected")
                else:
                    text = stt.transcribe(pcm, BASE, language="tr", wake=True)
                    ms = (time.perf_counter() - t0) * 1000
                    matched = match_wake_phrase(text)[0]
            row = {"label": label, "src": src, "aug": kind, "burst": pcm is not None,
                   "text": text, "matched": matched, "verify_ms": round(ms, 1)}
            if args.probe_unbiased and pcm is not None:
                row["text_unbiased"] = stt.transcribe(pcm, BASE, language="tr", wake=True, bias=False)
            rows.append(row)
    pos = [r for r in rows if r["label"] == "pos"]
    neg = [r for r in rows if r["label"] == "neg"]
    tp = sum(r["matched"] for r in pos)
    fp = sum(r["matched"] for r in neg)
    lat = sorted(r["verify_ms"] for r in rows if r["burst"])
    summary = {
        "positives": len(pos), "negatives": len(neg),
        "true_wake_rate": round(tp / max(1, len(pos)), 4), "false_wake_rate": round(fp / max(1, len(neg)), 4),
        "tp": tp, "fp": fp,
        "verify_ms_p50": lat[len(lat) // 2] if lat else None, "verify_ms_p95": lat[int(len(lat) * 0.95)] if lat else None,
        "by_aug_pos": {k: f"{sum(r['matched'] for r in pos if r['aug']==k)}/{sum(1 for r in pos if r['aug']==k)}"
                       for k in ("clean", "fast", "slow", "quiet", "noisy")},
        "by_voice_pos": {},
        "false_wakes": [f"{r['src']}:{r['aug']} -> {r['text']}" for r in neg if r["matched"]][:40],
        "missed_samples": [f"{r['src']}:{r['aug']} -> {r['text']!r}" for r in pos if not r["matched"]][:40],
    }
    for r in pos:
        v = r["src"].rsplit(":", 1)[0]
        a, b = summary["by_voice_pos"].get(v, "0/0").split("/")
        summary["by_voice_pos"][v] = f"{int(a) + r['matched']}/{int(b) + 1}"
    print(json.dumps(summary, ensure_ascii=False, indent=1))
    if args.out:
        args.out.write_text(json.dumps({"summary": summary, "rows": rows}, ensure_ascii=False, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
