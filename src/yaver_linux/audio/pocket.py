"""Only inspect the approved local runtime/cache; never download or import torch in GUI."""
import os
from pathlib import Path

VOICES=('male_1','male_2','male_3','female_1','female_2','female_3')


def managed_dir():
    """Portable per-user location the installer uses (`./install.sh --with-pocket`)."""
    base=Path(os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')
    return base/'yaver-linux'/'pocket-tts'


def find_python(values):
    """Saved preference -> YAVER_POCKET_PYTHON -> managed per-user venv. None when no runtime exists."""
    for raw in (values.get('pocketPython',''), os.environ.get('YAVER_POCKET_PYTHON',''), str(managed_dir()/'.venv/bin/python')):
        if not str(raw or '').strip():
            continue
        p=Path(raw).expanduser()
        if p.is_file() and os.access(p,os.X_OK):
            return p
    return None


def assets(values):
    python=find_python(values)
    if python is None:
        raise ValueError('Pocket TTS Python 3.12 ortamı bulunamadı; Piper yedeği denenecek.')
    saved=values.get('pocketModel','').strip()
    if saved:
        candidates=[Path(saved).expanduser()]
    else:
        hub=Path(os.environ.get('HF_HUB_CACHE') or Path(os.environ.get('HF_HOME') or Path.home()/'.cache/huggingface')/'hub')
        cache=hub/'models--wite-tech--pocket-tts-turkish'
        candidates=[]
        try:
            revision=(cache/'refs/main').read_text().strip()
            if len(revision)==40 and all(c in '0123456789abcdef' for c in revision):
                candidates.append(cache/'snapshots'/revision)
        except OSError: pass
        candidates.extend(list((cache/'snapshots').glob('*'))[:12])
    voice=values.get('pocketVoice','male_1')
    if voice not in VOICES: raise ValueError('Geçersiz Pocket TTS sesi.')
    for model in candidates:
        required=('config.yaml','model.safetensors','tokenizer.model','voices/'+voice+'.wav')
        if all((model/name).is_file() and (model/name).stat().st_size>0 for name in required):
            return str(python),str(model.absolute())
    raise ValueError('Pocket TTS yerel önbelleği eksik; indirme yapılmadı. Piper yedeği denenecek.')
