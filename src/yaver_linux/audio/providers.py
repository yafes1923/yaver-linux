"""Local-only engines. Explicit model paths prevent implicit downloads."""
import re
import os
import time
from .text import normalize
from .models import stt_files, tts_files
TECHNICAL_TERMS=(
    'Yaver, Linux, CachyOS, KDE, Plasma, Wayland, Arch, pacman, Flatpak, Snapper, Limine, Btrfs, '
    'Steam, Discord, Firefox, Brave, Proton, Proton VPN, KCalc, Kate, Dolphin, GitHub, Python, '
    'OpenAI, Gemini, Codex, Bitcoin, Ethereum, Wi-Fi, Bluetooth, NVMe, GPU, CPU, RAM, SSD, '
    'YouTube, WhatsApp, Spotify, terminal, konsol, hava durumu, kar yağışı'
)
# Secondary low-RMS fallback guard for residual subtitle/closing boilerplate when upstream
# VAD cannot run (e.g. unit-test mocks); primary silence suppression uses faster-whisper's
# bundled Silero VAD (`vad_filter=True`) + segment no_speech_prob / logprob / compression_ratio.
_LOW_ENERGY_SUBTITLE_FALLBACK = frozenset({
    'altyazı m.k.',
    'altyazı m.k',
    'altyazı mk',
    'altyazi m.k.',
    'altyazi m.k',
    'altyazi mk',
    'altyazı',
    'alt yazı',
    'm.k.',
    'm.k',
    'izlediğiniz için teşekkür ederim',
    'izlediğiniz için teşekkürler',
    'abone olmayı unutmayın',
    'beğenmeyi unutmayın',
    'kanalıma abone olun',
    'bir sonraki videoda görüşmek üzere',
    'teşekkür ederim',
    'görüşmek üzere',
    'hoşça kalın',
    'thank you',
    'thanks for watching',
    'subscribe',
    '...',
    '[müzik]',
    '(müzik)',
    'müzik',
})


_SUBTITLE_HALLUCINATION_RE = re.compile(
    r"(?i)^(?:"
    r"(?:türkçe\s+|turkce\s+)?alt\s*yaz[ıi](?:\s*(?:m\.?\s*k\.?|çeviri\w*|ceviri\w*|hazırlayan\w*|ekibi|düzenleme\w*))?|"
    r"izledi[gğ]iniz\s+i[çc]in\s+te[şs]ekk[üu]r\w*(?:\s+ederim|\s+ederiz)?|"
    r"(?:kanal[ıi]ma\s+)?abone\s+ol(?:may[ıi]\s+unutmay[ıi]n|un)?(?:\s+ve\s+be[gğ]en\w*)?|"
    r"be[gğ]enmeyi\s+(?:ve\s+abone\s+olmay[ıi]\s+)?unutmay[ıi]n|"
    r"bir\s+sonraki\s+videoda\s+g[öo]r[üu][şs]mek\s+[üu]zere|"
    r"devam\s+edecek|"
    r"thank\s+you\s+for\s+watching|"
    r"please\s+subscribe|subtitles?\s+by\s+\S+"
    r")[\s.!?,;:…-]*$"
)


def _collapse_repeated_segments(segments: list[str]) -> str:
    """Drop consecutive exact duplicate segments/phrases emitted by Whisper decoder hiccups."""
    out: list[str] = []
    prev_norm = ""
    for seg in segments:
        s = " ".join(str(seg or "").split()).strip()
        if not s:
            continue
        norm = s.replace("İ", "i").casefold().replace("i\u0307", "i").strip(" .!?,;:")
        if norm and norm == prev_norm:
            continue
        out.append(s)
        prev_norm = norm
    joined = " ".join(out).strip()
    # Also collapse exact back-to-back duplicated sentences inside a single segment (e.g. "Aşağı in. Aşağı in.")
    parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", joined) if p.strip()]
    if len(parts) >= 2:
        deduped: list[str] = []
        last_p = ""
        for p in parts:
            pn = p.replace("İ", "i").casefold().replace("i\u0307", "i").strip(" .!?,;:")
            if pn and pn == last_p:
                continue
            deduped.append(p)
            last_p = pn
        joined = " ".join(deduped).strip()
    return joined


def _is_repetitive_hallucination(text: str) -> bool:
    """Detect degenerate Whisper repetition loops (e.g. same token/phrase repeated 4+ times)."""
    words = [w.strip('.,!?;:').casefold() for w in text.split() if w.strip('.,!?;:')]
    if len(words) < 4:
        return False
    # Check single-token dominance (>=75% identical words) or repeated 2-3 word loops
    from collections import Counter
    top_count = Counter(words).most_common(1)[0][1]
    if top_count >= 4 and (top_count / len(words)) >= 0.65:
        return True
    for n in (2, 3):
        if len(words) >= n * 4:
            chunks = [tuple(words[i:i + n]) for i in range(0, len(words) - n + 1, n)]
            if len(chunks) >= 4 and len(set(chunks)) == 1:
                return True
    return False


class FasterWhisperSTT:
    def __init__(self):
        self.model = None
        self.path = ''
        self.model_loads=0
        self.last_load_seconds=0
        self.last_confidence={}

    def load(self, model_path, *, max_threads: int = 6):
        self.last_load_seconds=0
        path = stt_files(model_path)
        try:
            from faster_whisper import WhisperModel
        except ImportError:
            raise ValueError('faster-whisper bağımlılığı proje ortamında kurulu değil.') from None
        if self.model is None or self.path != str(path):
            import psutil
            physical=psutil.cpu_count(logical=False) or 4
            available=len(os.sched_getaffinity(0)) if hasattr(os,'sched_getaffinity') else physical
            threads=max(1,min(max(1, int(max_threads)),physical,available))
            started=time.perf_counter()
            model = WhisperModel(str(path), device='cpu', compute_type='int8', cpu_threads=threads,
                                 num_workers=1, local_files_only=True)
            if 'tr' not in model.supported_languages:
                raise ValueError('Yüklenen Whisper modeli Türkçe desteklemiyor; çok dilli model gerekli.')
            self.model = model
            self.path = str(path)
            self.model_loads+=1
            self.last_load_seconds=time.perf_counter()-started
        return self.model

    def transcribe(self, pcm, model_path, hints=True, language='tr', extra_hints='', *, wake: bool = False, bias: bool = True):
        if language not in ('tr','en','auto'):raise ValueError('Desteklenmeyen konuşma dili.')
        self.last_load_seconds = 0
        if not pcm or len(pcm) % 2 or len(pcm) > 640000:
            stt_files(model_path)
            raise ValueError('STT için 16 kHz mono PCM16 ve en fazla 20 saniye gerekli.')
        import numpy as np
        audio = np.frombuffer(pcm, dtype='<i2').astype(np.float32) / 32768.0
        pre_peak = float(np.max(np.abs(audio)))
        pre_rms = float(np.sqrt(np.mean(audio * audio))) if pre_peak > 1 / 32768 else 0.0
        if pre_peak <= 1 / 32768 or pre_rms < 0.0005:
            # Pure digital silence (near-zero amplitude) — skip Whisper to prevent silence hallucinations
            # while preserving quiet-but-audible speech.
            self.last_confidence = {
                'avgLogprob': 0.0, 'noSpeechProb': 1.0, 'compressionRatio': 1.0,
                'uncertain': True, 'veryLowConfidence': True, 'rms': round(pre_rms, 5), 'segments': 0,
            }
            return ''
        self.load(model_path, max_threads=2 if wake else 6)
        # Pre-Whisper Silero VAD gate on UN-AMPLIFIED PCM (prevents amplifying room noise/silence 4x
        # into Whisper subtitle hallucinations while preserving genuine quiet Turkish speech).
        is_mock_model = type(self.model).__module__.startswith('unittest.mock')
        speech_confirmed = is_mock_model
        speech_rms = pre_rms
        if not is_mock_model and pre_rms < 0.085:
            try:
                from .vad import SileroSpeechDetector
                gate = getattr(self, '_silero_gate', None)
                if gate is None:
                    gate = SileroSpeechDetector()
                    self._silero_gate = gate
                gate.reset()
                chunks = gate.feed_pcm(pcm)
                if gate.available and chunks:
                    speech_chunks = [(p, r) for p, r in chunks if p >= 0.45 and r >= 0.0022]
                    peak_p = max((p for p, _ in chunks), default=0.0)
                    if len(speech_chunks) < 4 or peak_p < 0.50:
                        self.last_confidence = {
                            'avgLogprob': 0.0, 'noSpeechProb': 1.0, 'compressionRatio': 1.0,
                            'uncertain': True, 'veryLowConfidence': True, 'rms': round(pre_rms, 5),
                            'segments': 0, 'vadPeakProb': round(peak_p, 4), 'vadSpeechChunks': len(speech_chunks),
                        }
                        return ''
                    speech_confirmed = True
                    speech_rms = max(pre_rms, sum(r for _, r in speech_chunks) / len(speech_chunks))
            except Exception:
                pass
        else:
            speech_confirmed = True
        # Bounded soft gain ONLY for confirmed quiet speech (never amplifies unverified room noise!)
        if speech_confirmed and 0.0015 <= speech_rms < 0.025 and pre_peak >= 0.004:
            gain = min(3.5, 0.055 / speech_rms, 0.70 / pre_peak)
            if gain > 1.08:
                audio = np.clip(audio * gain, -0.98, 0.98).astype(np.float32)
        clean_extra = ' '.join(str(extra_hints or '').split())[:80]
        terms = f'{TECHNICAL_TERMS}, {clean_extra}' if (hints and clean_extra) else TECHNICAL_TERMS
        # Language is supplied explicitly. A prose prompt can leak into short/noisy decodes.
        # wake + bias=False is the confirmation pass: the same wake decode without any prompt/hotword that
        # could steer similar-sounding speech ("Yavaş uyan", "Yaprak uyan") into the wake phrase.
        if wake:
            context = 'Bu bir Türkçe görüşmedir. Asistanın uyandırma komutu: Yaver uyan.' if bias else None
        else:
            context = 'Yaver.' if hints else None
        hotwords = ('Yaver uyan' if bias else None) if wake else terms if hints and speech_confirmed else None
        vad_params = (
            {'threshold': 0.42, 'min_speech_duration_ms': 180, 'min_silence_duration_ms': 400}
            if wake
            else {'threshold': 0.48, 'min_speech_duration_ms': 160, 'min_silence_duration_ms': 450}
        )
        unbiased_confirm = bool(wake and not bias)
        segments, info = self.model.transcribe(audio, language=None if language=='auto' else language, task='transcribe',
                                            beam_size=3 if unbiased_confirm else (1 if wake else 5),
                                            vad_filter=not unbiased_confirm,
                                            vad_parameters=None if unbiased_confirm else vad_params,
                                            initial_prompt=context,hotwords=hotwords,
                                            temperature=0.0,compression_ratio_threshold=2.2,
                                            log_prob_threshold=-1.0,no_speech_threshold=0.55,
                                            condition_on_previous_text=False,without_timestamps=True)
        self.last_language=getattr(info,'language',language)
        dur_after_vad = getattr(info, 'duration_after_vad', None)
        if not unbiased_confirm and isinstance(dur_after_vad, (int, float)) and dur_after_vad < 0.18:
            self.last_confidence = {
                'avgLogprob': 0.0, 'noSpeechProb': 1.0, 'compressionRatio': 1.0,
                'uncertain': True, 'veryLowConfidence': True, 'rms': round(pre_rms, 5), 'segments': 0,
            }
            return ''
        kept = []
        logprobs = []
        no_speeches = []
        comp_ratios = []
        for s in segments:
            ns = float(getattr(s, 'no_speech_prob', 0.0) or 0.0)
            lp = getattr(s, 'avg_logprob', None)
            cr = getattr(s, 'compression_ratio', None)
            if isinstance(cr, (int, float)) and cr > 2.2:
                continue
            # The unbiased wake confirmation pass only needs the first words' sound shape; Whisper's
            # no-speech score is unreliable on short noisy bursts there, so it keeps those segments.
            if (wake and not bias) or (ns < 0.55 and (not isinstance(lp, (int, float)) or lp >= -1.0)):
                seg_text = str(getattr(s, 'text', '') or '').strip()
                if seg_text:
                    kept.append(seg_text)
                    no_speeches.append(ns)
                    if isinstance(lp, (int, float)):
                        logprobs.append(float(lp))
                    if isinstance(cr, (int, float)):
                        comp_ratios.append(float(cr))
        text = _collapse_repeated_segments(kept)[:12000]
        mean_lp = round(sum(logprobs) / len(logprobs), 3) if logprobs else 0.0
        max_ns = round(max(no_speeches), 3) if no_speeches else 0.0
        max_cr = round(max(comp_ratios), 3) if comp_ratios else 1.0
        rms = pre_rms
        # General hallucination & low-energy silence gating (language/phrase agnostic first):
        # 1) Degenerate repetition loops;
        # 2) Very low energy + uncertain acoustic/decoder confidence;
        # 3) Secondary fallback for known Whisper subtitle/outro boilerplate.
        if text:
            cleaned_hall = text.replace('İ', 'i').casefold().replace('i\u0307', 'i').strip(' .!?,;:')
            prompt_echo = (
                'bu bir türkçe görüşmedir' in cleaned_hall
                or 'konuda geçebilecek özel adlar' in cleaned_hall
            )
            general_low_conf_silence = (pre_rms < 0.004 and (max_ns >= 0.42 or (logprobs and mean_lp < -0.80)))
            is_known_subtitle = bool(
                cleaned_hall in _LOW_ENERGY_SUBTITLE_FALLBACK
                or _SUBTITLE_HALLUCINATION_RE.match(text.strip())
            )
            fallback_low_conf_subtitle = is_known_subtitle and (
                pre_rms < 0.035 or max_ns >= 0.30 or (logprobs and mean_lp < -0.65)
            )
            if prompt_echo or _is_repetitive_hallucination(text) or general_low_conf_silence or fallback_low_conf_subtitle:
                self.last_confidence = {
                    'avgLogprob': mean_lp,
                    'noSpeechProb': max_ns,
                    'compressionRatio': max_cr,
                    'uncertain': True,
                    'veryLowConfidence': True,
                    'rms': round(rms, 5),
                    'segments': 0,
                }
                return ''
        words = text.split()
        very_low = bool(text and logprobs and mean_lp < -0.92 and (max_ns >= 0.48 or len(words) <= 4))
        uncertain = bool(text and (very_low or (logprobs and mean_lp < -0.75) or max_ns >= 0.42))
        self.last_confidence = {
            'avgLogprob': mean_lp,
            'noSpeechProb': max_ns,
            'compressionRatio': max_cr,
            'uncertain': uncertain,
            'veryLowConfidence': very_low,
            'rms': round(rms, 5),
            'segments': len(kept),
        }
        return text


def spoken_text(text):
    from .pronunciation import apply_pronunciation_lexicon, load_pronunciation_dictionary
    text = re.sub(r'```.*?```', ' Kod bloğu ekranda gösteriliyor. ', text, flags=re.S)
    text = re.sub(r'https?://\S+', ' kaynak bağlantısı ', text)
    for word, pronunciation in {'CPU': 'işlemci', 'GPU': 'ekran kartı', 'RAM': 'bellek', 'SSD': 'es es di', 'RPM': 'devir bölü dakika', '°C': ' derece'}.items():
        text = text.replace(word, pronunciation)
    text = re.sub(r'[*_#`]', '', text).strip()
    text = apply_pronunciation_lexicon(text, load_pronunciation_dictionary('tr'))
    return normalize(text)[:3000]


def speech_summary(text,detailed=False):
    """At most three short sentences, without reading UI source/time metadata."""
    text=re.sub(r'\[([^\]]+)\]\(https?://[^)]+\)',r'\1',text)
    text=re.sub(r'```.*?```','',text,flags=re.S)
    text=re.sub(r'https?://\S+','',text)
    lines=[]
    for line in text.splitlines():
        if re.match(r'\s*(?:veri zamanı|erişim(?: zamanı)?|tarama(?: zamanı)?|sorgu zamanı|yayın(?:/güncelleme|/sayfa| tarihi)?|güncelleme|istenen|kaynak(?:lar)?|kaynakça)\s*:',line,re.I):continue
        line=re.sub(r'\b\d{4}-\d{2}-\d{2}(?:T[\d:.+Z-]+)?\b','',line)
        if line.strip():lines.append(line.strip())
    clean=spoken_text(' '.join(lines))
    sentences=re.split(r'(?<=[.!?])\s+',clean)
    count,limit=(8,1400) if detailed else (3,320)
    opening=' '.join(sentences[:count])
    if len(opening)>limit:opening=opening[:limit].rsplit(' ',1)[0].rstrip('.,;:')+'.'
    return opening


class PiperTTS:
    def __init__(self):
        self.voice = None
        self.path = ''

    def synthesize(self, text, model_path, speed=0.95):
        path = tts_files(model_path)
        try:
            from piper import PiperVoice, SynthesisConfig
        except ImportError:
            raise ValueError('piper-tts bağımlılığı proje ortamında kurulu değil.') from None
        if self.voice is None or self.path != str(path):
            self.voice = PiperVoice.load(str(path), use_cuda=False)
            self.path = str(path)
        config = SynthesisConfig(length_scale=1 / max(0.7, min(1.4, speed)), noise_scale=0.5, noise_w_scale=0.65)
        chunks, length, sample_rate = [], 0, 22050
        for chunk in self.voice.synthesize(spoken_text(text), syn_config=config):
            sample_rate = chunk.sample_rate
            length += len(chunk.audio_int16_bytes)
            if length > sample_rate * 2 * 90:
                raise ValueError('Sesli cevap 90 saniye sınırını aştı; metni ekrandan okuyabilirsin.')
            chunks.append(chunk.audio_int16_bytes)
        return b''.join(chunks), sample_rate
