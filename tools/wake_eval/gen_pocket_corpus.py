"""Uyandırma değerlendirme ses kümesi üretir (Pocket TTS Türkçe, 6 erkek/kadın ses).

Python 3.12 Pocket ortamında çalışır; çevrimdışı, yalnız yerel önbellek. Çıktı: <out>/<etiket>__<ses>__<n>.npy
(int16, örnekleme hızı dosyanın yanında `rate.txt`). Kişisel veri içermez.
"""
import json
import os
import sys
from pathlib import Path

os.environ.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", OMP_NUM_THREADS="6")


def main() -> None:
    model_dir, phrases_json, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
    voices = sys.argv[4].split(",") if len(sys.argv) > 4 else ["male_1", "male_2", "male_3", "female_1", "female_2", "female_3"]
    out.mkdir(parents=True, exist_ok=True)
    import numpy as np
    from pocket_tts_turkish import TurkishTTS

    model = TurkishTTS.from_pretrained(str(model_dir), device="cpu", token=False)
    (out / "rate.txt").write_text(str(model.sample_rate))
    phrases = json.loads(phrases_json.read_text(encoding="utf-8"))
    for label, items in phrases.items():
        for idx, text in enumerate(items):
            for voice in voices:
                target = out / f"{label}__{voice}__{idx:03d}.npy"
                if target.exists():
                    continue
                pieces = []
                stream = model.stream(text, voice=voice)
                try:
                    for piece in stream:
                        pieces.append(np.asarray(piece, dtype=np.float32).reshape(-1))
                finally:
                    stream.close()
                audio = np.clip(np.concatenate(pieces), -1, 1) if pieces else np.zeros(1, np.float32)
                np.save(target, (audio * 32767).astype("<i2"))
                print(target.name, flush=True)


if __name__ == "__main__":
    main()
