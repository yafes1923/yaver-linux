"""Daily spoken Turkish greeting with persistent local calendar-day gate.

Policy:
- Runs at most once per local calendar day (YYYY-MM-DD in the system's local timezone).
- Persists the date of the last *successful* spoken greeting atomically (0600, O_NOFOLLOW).
- Restarting the application or rebooting the computer on the same local calendar day
  does NOT reset this limit.
- Pure local Turkish text generation: consumes zero AI model quota and zero network calls.
- Never gates critical security notifications (handled independently by Guardian/speech policy).
"""
from __future__ import annotations

from datetime import datetime
import json
import os
from pathlib import Path
import re
from typing import Any, Callable

_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def local_now() -> datetime:
    """Return current timezone-aware local datetime."""
    return datetime.now().astimezone()


def _to_local_datetime(now_dt: datetime | None, now_fn: Callable[[], datetime]) -> datetime:
    dt = now_dt if now_dt is not None else now_fn()
    if dt.tzinfo is None:
        return dt.astimezone()
    return dt


def current_boot_id() -> str:
    """Read Linux kernel boot UUID (empty string if unavailable)."""
    try:
        p = Path("/proc/sys/kernel/random/boot_id")
        if p.is_file():
            return p.read_text(encoding="utf-8").strip()[:64]
    except OSError:
        pass
    return ""


def _clean_user_name(raw: str) -> str:
    cleaned = "".join(ch for ch in str(raw or "") if ch.isprintable()).strip()
    cleaned = " ".join(cleaned.split())[:60]
    return cleaned


_CLOSINGS = (
    "Bugün neyle başlayalım?",
    "Hazır olduğunda buradayım.",
    "Yardım etmemi istediğin bir şey olursa söylemen yeterli.",
    "Aklındaki ilk işi birlikte halledelim mi?",
)


def choose_greeting_variant(iso_date: str, previous: int | None = None, count: int = len(_CLOSINGS)) -> int:
    """Stable per-day phrasing that changes from day to day and never repeats the previous day's."""
    seed = sum((i + 1) * ord(ch) for i, ch in enumerate(str(iso_date or "")))
    idx = seed % count
    if previous is not None and idx == int(previous) % count:
        idx = (idx + 1) % count
    return idx


def _degrees(value: Any) -> str:
    n = int(round(float(value)))
    return f"eksi {abs(n)} derece" if n < 0 else f"{n} derece"


def weather_sentence_tr(weather: dict[str, Any] | None) -> str:
    """One spoken sentence from measured weather only; empty when nothing was measured."""
    w = weather if isinstance(weather, dict) else {}
    if not w.get("available"):
        return ""
    place = str(w.get("location") or "").strip()
    parts = []
    if isinstance(w.get("temp_c"), (int, float)):
        now = f"şu an {_degrees(w['temp_c'])}"
        if w.get("condition_tr"):
            now += f", hava {w['condition_tr']}"
        parts.append(now)
    elif w.get("condition_tr"):
        parts.append(f"hava {w['condition_tr']}")
    if isinstance(w.get("max_c"), (int, float)):
        parts.append(f"gün içinde en yüksek {_degrees(w['max_c'])} bekleniyor")
    if not parts:
        return ""
    head = f"{place} için " if place else ""
    sentence = head + "; ".join(parts) + "."
    sentence = sentence[0].upper() + sentence[1:]
    warning = str(w.get("warning_tr") or "").strip()
    if warning:
        sentence += f" Dikkat: {warning.split(' (')[0]} var."
    return sentence


def build_daily_greeting_text(
    now_local: datetime | None = None,
    user_name: str = "",
    *,
    weather: dict[str, Any] | None = None,
    variant: int | None = None,
) -> str:
    """Build a short, warm Turkish spoken greeting from local facts only (zero AI quota)."""
    dt = _to_local_datetime(now_local, local_now)
    name = _clean_user_name(user_name)
    nm = f" {name}" if name else ""
    hour = dt.hour
    if 5 <= hour < 12:
        salutation = f"Günaydın{nm}."
    elif 12 <= hour < 18:
        salutation = f"İyi günler{nm}."
    elif 18 <= hour < 23:
        salutation = f"İyi akşamlar{nm}."
    else:
        # "İyi geceler" is a farewell in Turkish; a late greeting says hello instead.
        salutation = f"Merhaba{nm}, bu saatte de buradayım."
    weekday = dt.weekday()
    if weekday == 0 and hour < 18:
        day_note = "Yeni haftaya hoş geldin."
    elif weekday == 4 and hour < 18:
        day_note = "Haftanın son iş günündeyiz."
    elif weekday >= 5:
        day_note = "Hafta sonu keyifli geçsin."
    else:
        day_note = ""
    idx = choose_greeting_variant(dt.date().isoformat()) if variant is None else int(variant) % len(_CLOSINGS)
    pieces = [salutation, day_note, weather_sentence_tr(weather), _CLOSINGS[idx]]
    return " ".join(p for p in pieces if p)


def format_date_tr(iso_date: str) -> str:
    """Format YYYY-MM-DD as DD.MM.YYYY for Turkish UI display."""
    s = str(iso_date or "").strip()
    if not _ISO_DATE_RE.match(s):
        return ""
    y, m, d = s.split("-")
    return f"{d}.{m}.{y}"


class DailyVoiceGreetingStore:
    """Atomic, profile-scoped persistent store for the last successful daily spoken greeting."""

    FILENAME = "daily-greeting.json"

    def __init__(
        self,
        runtime_dir: Path,
        *,
        now_fn: Callable[[], datetime] | None = None,
        boot_id_fn: Callable[[], str] | None = None,
    ) -> None:
        self.runtime_dir = Path(runtime_dir)
        self.path = self.runtime_dir / self.FILENAME
        self._now_fn = now_fn or local_now
        self._boot_id_fn = boot_id_fn or current_boot_id

    def load(self) -> dict[str, Any]:
        """Load persisted greeting state safely without mutating corrupt files."""
        if self.path.is_symlink():
            raise ValueError("Sesli karşılama durum dosyası sembolik bağlantı olamaz.")
        if not self.path.is_file():
            return {}
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}
        if not isinstance(raw, dict):
            return {}
        date_val = str(raw.get("last_success_date") or "").strip()
        if date_val and not _ISO_DATE_RE.match(date_val):
            date_val = ""
        return {
            "last_success_date": date_val,
            "last_success_at": str(raw.get("last_success_at") or "").strip()[:48],
            "last_boot_id": str(raw.get("last_boot_id") or "").strip()[:64],
            "timezone": str(raw.get("timezone") or "").strip()[:64],
            "engine": str(raw.get("engine") or "").strip()[:32],
        }

    def last_success_date(self) -> str:
        try:
            return str(self.load().get("last_success_date") or "")
        except ValueError:
            return ""

    def last_variant(self) -> int | None:
        try:
            value = self.load().get("last_variant")
        except ValueError:
            return None
        return int(value) if isinstance(value, int) else None

    def today_local_date(self, now_dt: datetime | None = None) -> str:
        return _to_local_datetime(now_dt, self._now_fn).date().isoformat()

    def already_greeted_on(self, now_dt: datetime | None = None) -> bool:
        """Return True iff a spoken greeting already succeeded on this local calendar day."""
        try:
            saved = self.load().get("last_success_date") or ""
        except ValueError:
            # Fail closed on symlink tampering so we do not follow untrusted links.
            return True
        if not saved:
            return False
        return saved == self.today_local_date(now_dt)

    def can_greet(
        self,
        *,
        enabled: bool,
        voice_enabled: bool = True,
        now_dt: datetime | None = None,
    ) -> tuple[bool, str]:
        """Decide whether the daily spoken greeting is eligible today."""
        if not enabled:
            return False, "disabled"
        if not voice_enabled:
            return False, "voice_disabled"
        if self.path.is_symlink():
            return False, "invalid_state_path"
        if self.already_greeted_on(now_dt):
            return False, "already_greeted_today"
        return True, "eligible"

    def mark_succeeded(
        self,
        *,
        now_dt: datetime | None = None,
        boot_id: str | None = None,
        engine: str = "",
        variant: int | None = None,
    ) -> dict[str, Any]:
        """Atomically persist the local calendar date after TTS playback completes cleanly."""
        if self.path.is_symlink():
            raise ValueError("Sesli karşılama durum dosyası sembolik bağlantı olamaz.")
        dt = _to_local_datetime(now_dt, self._now_fn)
        payload = {
            "last_success_date": dt.date().isoformat(),
            "last_success_at": dt.isoformat(timespec="seconds"),
            "last_boot_id": str(boot_id if boot_id is not None else self._boot_id_fn() or "")[:64],
            "timezone": str(dt.tzname() or "")[:64],
            "engine": str(engine or "").strip()[:32],
        }
        if variant is not None:
            payload["last_variant"] = int(variant)
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as stream:
                json.dump(payload, stream, ensure_ascii=False, indent=2)
                stream.flush()
                os.fsync(stream.fileno())
            tmp.replace(self.path)
        finally:
            try:
                tmp.unlink(missing_ok=True)
            except OSError:
                pass
        return payload

    def status_text(
        self,
        *,
        enabled: bool,
        voice_enabled: bool = True,
        now_dt: datetime | None = None,
    ) -> str:
        """Return concise Turkish status text for the Settings screen."""
        last_iso = self.last_success_date()
        last_tr = format_date_tr(last_iso)
        if not enabled:
            suffix = f" Son karşılama: {last_tr}." if last_tr else ""
            return (
                "Kapalı · Etkinleştirildiğinde Yaver penceresi gün içinde ilk kez açıldığında kısa Türkçe karşılama yapılır "
                f"(kritik güvenlik uyarıları bu sınıra tabi değildir).{suffix}"
            )
        if not voice_enabled:
            return "Etkin ancak Sesli Asistan kapalı olduğu için sesli karşılama çalışmayacak."
        if last_tr:
            today_note = " (bugün tamamlandı)" if last_iso == self.today_local_date(now_dt) else ""
            return (
                f"Etkin · Son başarılı karşılama: {last_tr}{today_note} · "
                "Günde en fazla 1 kez, model kotası tüketmez (kritik güvenlik uyarıları hariç)."
            )
        return (
            "Etkin · Henüz kaydedilmiş karşılama yok · "
            "Yaver penceresi gün içinde ilk kez açıldığında çalışır, model kotası tüketmez."
        )
