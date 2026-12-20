# SPDX-License-Identifier: GPL-3.0-or-later
"""Kullanıcının doğal dille belirttiği yanıt biçimi ve video/öğretim tercihlerini algılar.

Sabit kuralları şişirmeden yalnızca kullanıcı açık bir sunum biçimi istediğinde
o tura özel kısa ve kesin Türkçe yönlendirme üretir:
- Yalnızca internetten bulunan videolarla cevap (`videos_only`)
- Görsellerle anlatım (`visual_images`)
- Yazmadan / ağırlıklı sesli anlatım (`voice_only`)
- Ekranda uygulamalı gösterim / öğretim (`interactive_guide`)
- Videonun ilgili bölümünü / zaman damgasını açma (`video_open_section`)
- Videodaki anlatımı inceleyip adım adım uygulatma (`video_analyze_and_guide`)
"""
from __future__ import annotations

from dataclasses import dataclass
import re


_VIDEOS_ONLY_RE = re.compile(
    r"(?i)(?:sadece|yalnızca|yalnız)\s+(?:internet\w*\s+(?:bul\w*\s+)?)?video\w*(?:\s+ile|\s*la|\s*larla)?\s*(?:cevap|yanıt|anlat|göster|ver)?|"
    r"\bvideo\w*\s+ile\s+cevap\s+ver\b"
)
_VIDEO_PRODUCTION_RE = re.compile(
    r"(?i)\bvideo\w*\s+(?:oluştur|üret|render|kurgula|montaj|düzenle|kaydet|ekran\s+kayd|hazırla)\w*\b|"
    r"\b(?:tanıtım|reklam|animasyon)\s+video\w*\b"
)
_VIDEO_REQUEST_RE = re.compile(
    r"(?i)\b(?:(?:youtube|vimeo|eğitim|kurulum|rehber|anlatım|türkçe|ingilizce|ilgili)\s+)?video(?:lar(?:ı|ını|dan)?|su|sunu)?\s+"
    r"(?:bul|ara|öner|listele|göster|getir|paylaş|ver)\w*\b|"
    r"\b(?:bana|şunun\s+hakkında|hakkında)\b.{0,45}\bvideo(?:lar(?:ı|ını)?|su)?\s+(?:bul|ara|öner|listele|göster|getir|paylaş)\w*\b|"
    r"\byoutube['’]?(?:da|ta|dan|tan)?\s+.{0,40}\bvideo\w*\s+(?:bul|ara|öner|göster)\w*\b"
)
_VISUAL_IMAGES_RE = re.compile(
    r"(?i)\b(?:görsel\w*|resim\w*|şema\w*|diyagram\w*)\s*(?:ile|lerle|larla)\s*(?:anlat|göster|açıkla|cevapla)\b|"
    r"\b(?:sadece|yalnızca)\s+(?:görsel\w*|resim\w*)\b"
)
_VOICE_ONLY_RE = re.compile(
    r"(?i)\byazma\s*[,;.]?\s*sesli\s*(?:anlat|söyle|oku|cevapla)\b|"
    r"\b(?:sadece|yalnızca|yalnız)\s+sesli\s*(?:anlat|söyle|cevapla|konuş)\b|"
    r"\byazılı\s+(?:cevap|yanıt)\s+verme\b"
)
_INTERACTIVE_GUIDE_RE = re.compile(
    r"(?i)\bekranda\s+uygulamalı\s+(?:göster|anlat|öğret)\b|"
    r"\bbana\s+(?:adım\s+adım\s+)?uygulat\b|"
    r"\bekranda\s+işaretle\w*\s+(?:göster|öğret|anlat)\b"
)
_VIDEO_OPEN_SECTION_RE = re.compile(
    r"(?i)\bvideo\w*\s+(?:ilgili\s+)?(?:bölüm\w*|kısm\w*|dakika\w*|saniye\w*|zaman\w*)\s*(?:aç|git|göster)\b|"
    r"\bilgili\s+bölüm\w*\s+aç\b"
)
_VIDEO_ANALYZE_AND_GUIDE_RE = re.compile(
    r"(?i)\bvideo\w*\s+(?:anlatım\w*|içeri\w*|adım\w*)\s+(?:incele|analiz\s+et|özetle)\w*\s+(?:ve\s+)?(?:bana\s+)?uygulat\b|"
    r"\bvideo\w*\s+(?:incele|bak)\w*.*?\buygulat\b"
)
_VIDEO_URL_RE = re.compile(
    r"https?://(?:www\.|m\.)?(?:youtube\.com/watch\?[^\s<>\"']+|youtu\.be/[A-Za-z0-9_-]{6,20}[^\s<>\"']*|vimeo\.com/\d+[^\s<>\"']*)",
    re.I,
)


@dataclass(frozen=True)
class ResponseFormatRequest:
    modes: tuple[str, ...] = ()
    video_urls: tuple[str, ...] = ()
    prefer_turkish_videos: bool = True

    @property
    def active(self) -> bool:
        return bool(self.modes)

    def has(self, mode: str) -> bool:
        return mode in self.modes


def detect_response_format(user_text: str) -> ResponseFormatRequest:
    text = str(user_text or "").strip()
    if not text:
        return ResponseFormatRequest()
    modes: list[str] = []
    if _VIDEO_ANALYZE_AND_GUIDE_RE.search(text):
        modes.append("video_analyze_and_guide")
    if _VIDEO_OPEN_SECTION_RE.search(text):
        modes.append("video_open_section")
    if _VIDEOS_ONLY_RE.search(text):
        modes.append("videos_only")
    elif (
        "video_analyze_and_guide" not in modes
        and "video_open_section" not in modes
        and not _VIDEO_PRODUCTION_RE.search(text)
        and _VIDEO_REQUEST_RE.search(text)
    ):
        modes.append("video_request")
    if _VISUAL_IMAGES_RE.search(text):
        modes.append("visual_images")
    if _VOICE_ONLY_RE.search(text):
        modes.append("voice_only")
    if _INTERACTIVE_GUIDE_RE.search(text) and "video_analyze_and_guide" not in modes:
        modes.append("interactive_guide")
    urls = tuple(dict.fromkeys(m.group(0).rstrip(".,;)") for m in _VIDEO_URL_RE.finditer(text)))
    prefer_tr = not bool(re.search(r"(?i)\b(?:ingilizce|english)\s+video", text))
    return ResponseFormatRequest(modes=tuple(modes), video_urls=urls, prefer_turkish_videos=prefer_tr)


def build_response_format_directive(user_text: str) -> str:
    """Kullanıcı özel bir yanıt biçimi istediyse kısa ve bağlayıcı Türkçe tur yönergesi döndürür."""
    req = detect_response_format(user_text)
    if not req.active:
        return ""
    lines = ["Kullanıcının bu turdaki açık yanıt biçimi tercihi:"]
    if req.has("videos_only"):
        lines.append(
            "- Yalnızca gerçek, doğrulanmış video bağlantılarıyla cevap ver (`yaver_discover_tools` ile `web.search_videos` "
            "aracını keşfedip çağır; "
            + ("Türkçe içerikleri önceliklendir" if req.prefer_turkish_videos else "istenen dilde ara")
            + "). Giriş, kapanış veya gereksiz uzun metin yazma; her maddeyi mutlaka tıklanabilir `[Başlık](URL)` "
            "bağlantısı + araçta varsa `Kanal · Süre` + 1 kısa açıklama satırı olarak listele (eksik metadata uydurma). "
            "Video bulma ile video içeriğini analiz etmeyi karıştırma; altyazısı okunmayan videoyu izlemiş gibi anlatma."
        )
    if req.has("video_request"):
        lines.append(
            "- `yaver_discover_tools` ile `web.search_videos` aracını keşfedip çağır ("
            + ("Türkçe içerikleri önceliklendir" if req.prefer_turkish_videos else "istenen dilde ara")
            + "). Her video için mutlaka gerçek tıklanabilir `[Başlık](URL)` bağlantısını ve araçta varsa `Kanal · Süre` "
            "ile kısa açıklamasını yaz (eksik alanları uydurma). Altyazısı okunmayan videoyu izlemiş gibi anlatma."
        )
    if req.has("visual_images"):
        lines.append(
            "- Yalnızca metin/ASCII şema çizmekle yetinme; mutlaka `media.generate_image` veya `web.search_images` ile "
            "gerçek görsel üret/bul ve her görselin altına kısa, anlaşılır Türkçe açıklama yaz."
        )
    if req.has("voice_only"):
        lines.append(
            "- Kullanıcı sesli anlatım istedi: konuşmaya uygun, kısa, akıcı ve işaretlemesiz (Markdown/URL okumayan) "
            "doğal Türkçe cümleler kur."
        )
    if req.has("interactive_guide"):
        lines.append(
            "- Kullanıcı istemedikçe kontrolü devralma; `desktop.show_step` (`desktop_show_step`) ile ekranda "
            "ilgili öğeyi işaretleyip adım adım rehberlik et ve kullanıcının ilerleyişini izle."
        )
    if req.has("video_open_section"):
        lines.append(
            "- Önce `yaver_discover_tools` ile `web.inspect_video_transcript` aracını keşfedip çağırarak erişilebilir "
            "altyazıdan ilgili bölümün gerçek zaman damgasını bul; doğrulanmış `?t=<saniye>s` bağlantısıyla aç (`desktop.open_url`). "
            "Altyazı erişilemiyorsa zaman damgası uydurma."
        )
    if req.has("video_analyze_and_guide"):
        lines.append(
            "- Önce `yaver_discover_tools` ile `web.inspect_video_transcript` aracını keşfedip çağırarak videonun erişilebilir "
            "altyazısını gerçekten incele; altyazı alınamazsa izlemiş gibi davranma ve açıkça bildir. Altyazı doğrulanırsa adımları "
            "çıkarıp kontrolü devralmadan `desktop.show_step` (`desktop_show_step`) ile kullanıcıya adım adım uygulat."
        )
    return "\n".join(lines)
