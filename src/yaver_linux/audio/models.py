"""Local asset validation: no SDK fallback downloads, no model loading in GUI."""
import json
import os
from itertools import islice
from pathlib import Path
from urllib.parse import urlsplit, unquote

STT_FILES=('model.bin','config.json','tokenizer.json','vocabulary.json')


def local_model_path(value):
    value=str(value or '').strip()
    if not value: return ''
    if value.startswith('file:'):
        url=urlsplit(value)
        if url.netloc not in ('','localhost') or not url.path or url.query or url.fragment:
            raise ValueError('Whisper için bu cihazdaki model klasörünü seç.')
        value=unquote(url.path)
    elif '://' in value:
        raise ValueError('Whisper için bu cihazdaki model klasörünü seç.')
    return str(Path(value).expanduser().absolute())


def stt_files(model_path):
    model_path=local_model_path(model_path)
    path=Path(model_path)
    if not model_path or not path.is_dir():
        raise ValueError('Whisper model klasörü bulunamadı. Kaydedilen STT model yolunu kontrol et.')
    if path.name.endswith('.en'):
        raise ValueError('Yalnızca İngilizce Whisper modeli Türkçe için kullanılamaz; çok dilli modeli seç.')
    try:
        complete=all((path/name).is_file() and (path/name).stat().st_size>0 for name in STT_FILES[:3])
        complete=complete and any((path/name).is_file() and (path/name).stat().st_size>0
                                  for name in ('vocabulary.json','vocabulary.txt'))
    except OSError: raise ValueError('Whisper dosyaları okunamadı; erişim izinlerini kontrol et.') from None
    if not complete:
        raise ValueError('Whisper kurulumu eksik: model.bin, config.json, tokenizer.json ve vocabulary.json veya vocabulary.txt gerekli. Eksikler otomatik indirilmez.')
    return path


def discover_models(project_models, data_home=None, hf_hub=None):
    """Known model directories only; never crawl personal files or read HF tokens."""
    project_models=Path(project_models)
    data_home=Path(data_home or os.environ.get('XDG_DATA_HOME') or Path.home()/'.local/share')
    hf_hub=Path(hf_hub or os.environ.get('HF_HUB_CACHE') or
                Path(os.environ.get('HF_HOME') or Path.home()/'.cache/huggingface')/'hub')
    roots=[project_models,data_home/'yaver-linux/models',data_home/'piper',data_home/'piper/voices']
    stt_candidates=[root/name for name in ('faster-whisper-large-v3-turbo','faster-whisper-base') for root in roots]
    cache=hf_hub/'models--Systran--faster-whisper-base'
    try:
        with (cache/'refs/main').open() as stream: revision=stream.read(81).strip()
        if len(revision)==40 and all(c in '0123456789abcdef' for c in revision):
            stt_candidates.append(cache/'snapshots'/revision)
    except (OSError,UnicodeError): pass
    stt_candidates.extend(islice((cache/'snapshots').glob('*'),12))
    discovered={}
    for key,candidates,validate in (('sttModel',stt_candidates,stt_files),
                                    ('ttsModel',[root/'tr_TR-dfki-medium.onnx' for root in roots],tts_files)):
        for candidate in candidates:
            try: validate(str(candidate))
            except (OSError,ValueError): continue
            discovered[key]=str(candidate); break
    return discovered


def tts_files(model_path):
    path=Path(model_path).expanduser()
    try: valid=bool(model_path) and path.is_file() and path.suffix=='.onnx' and path.stat().st_size>0
    except OSError: valid=False
    if not valid:
        raise ValueError('Türkçe Piper ONNX modeli bulunamadı. Ses kurulumu adımlarını aç veya sesli cevabı kapat.')
    config=Path(str(path)+'.json')
    try:
        if not config.is_file() or config.stat().st_size>65536: raise ValueError
        with config.open('rb') as stream: raw=stream.read(65537)
        if len(raw)>65536: raise ValueError
        data=json.loads(raw)
        if data.get('language',{}).get('code')!='tr_TR': raise ValueError
    except (OSError,ValueError,AttributeError):
        raise ValueError('Piper için geçerli, küçük boyutlu tr_TR JSON yapılandırması gerekli.') from None
    return path
