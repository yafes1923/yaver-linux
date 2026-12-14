"""Google Cloud Text-to-Speech Chirp 3 HD Türkçe doğal ses entegrasyonu.

Resmî belge ve fiyatlandırma doğrulaması (Google Cloud Text-to-Speech):
- Ücretsiz aylık kota (Chirp 3: HD): 1.000.000 karakter / ay.
- Ücretsiz kota sonrası tarife: 1.000.000 karakter başına 30 USD ($0,00003 / karakter).
- Varsayılan güvenli yerel aylık sınır: 950.000 karakter / ay (ücretsiz kotanın altında).
- Önemli: Google AI Pro aboneliği ile Google Cloud TTS faturalandırması tamamen ayrıdır.
- Yerel sayaç hesap genelinde sıfır ücret garantisi vermez (aynı Cloud projesini kullanan
  başka cihaz veya uygulamalar olabilir); kullanıcı açıkça izin vermedikçe ücretli kullanıma geçilmez.
- İnternet kesilirse, kota dolarsa, kimlik doğrulaması yoksa veya API hata verirse
  otomatik olarak yerel Piper / Pocket TTS motoruna düşer.
"""
from __future__ import annotations

import base64
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Iterator
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .providers import spoken_text

CHIRP3_OFFICIAL_FREE_TIER_CHARS = 1_000_000
CHIRP3_DEFAULT_MONTHLY_LIMIT_CHARS = 950_000
CHIRP3_PRICE_PER_MILLION_USD = 30.0
CHIRP3_DEFAULT_VOICE = "tr-TR-Chirp3-HD-Charon"
CHIRP3_SAMPLE_RATE = 24000
CHIRP3_API_BASE = "https://texttospeech.googleapis.com/v1"
CHIRP3_OAUTH_TOKEN_URL = "https://oauth2.googleapis.com/token"
CHIRP3_OAUTH_SCOPE = "https://www.googleapis.com/auth/cloud-platform"

# Google Cloud Text-to-Speech resmî Türkçe erkek Chirp 3 HD ses kataloğu
CURATED_TR_MALE_VOICES: tuple[dict[str, str], ...] = (
    {"id": "tr-TR-Chirp3-HD-Charon", "name": "Charon", "label": "Charon · Erkek · Doğal ve dengeli (Önerilen)", "gender": "MALE"},
    {"id": "tr-TR-Chirp3-HD-Algenib", "name": "Algenib", "label": "Algenib · Erkek · Derin ve tok", "gender": "MALE"},
    {"id": "tr-TR-Chirp3-HD-Orus", "name": "Orus", "label": "Orus · Erkek · Net ve ciddi", "gender": "MALE"},
    {"id": "tr-TR-Chirp3-HD-Fenrir", "name": "Fenrir", "label": "Fenrir · Erkek · Enerjik ve canlı", "gender": "MALE"},
    {"id": "tr-TR-Chirp3-HD-Umbriel", "name": "Umbriel", "label": "Umbriel · Erkek · Sakin ve akıcı", "gender": "MALE"},
    {"id": "tr-TR-Chirp3-HD-Puck", "name": "Puck", "label": "Puck · Erkek · Samimi ve hızlı", "gender": "MALE"},
    {"id": "tr-TR-Chirp3-HD-Enceladus", "name": "Enceladus", "label": "Enceladus · Erkek · Yumuşak tonlu", "gender": "MALE"},
    {"id": "tr-TR-Chirp3-HD-Iapetus", "name": "Iapetus", "label": "Iapetus · Erkek · Açık ve anlaşılır", "gender": "MALE"},
    {"id": "tr-TR-Chirp3-HD-Alnilam", "name": "Alnilam", "label": "Alnilam · Erkek · Kararlı ton", "gender": "MALE"},
    {"id": "tr-TR-Chirp3-HD-Rasalgethi", "name": "Rasalgethi", "label": "Rasalgethi · Erkek · Bilgilendirici", "gender": "MALE"},
    {"id": "tr-TR-Chirp3-HD-Schedar", "name": "Schedar", "label": "Schedar · Erkek · Dengeli anlatım", "gender": "MALE"},
    {"id": "tr-TR-Chirp3-HD-Zubenelgenubi", "name": "Zubenelgenubi", "label": "Zubenelgenubi · Erkek · Rahat konuşma", "gender": "MALE"},
    {"id": "tr-TR-Chirp3-HD-Sadaltager", "name": "Sadaltager", "label": "Sadaltager · Erkek · Olgun ve sakin", "gender": "MALE"},
    {"id": "tr-TR-Chirp3-HD-Sadachbia", "name": "Sadachbia", "label": "Sadachbia · Erkek · Akıcı anlatıcı", "gender": "MALE"},
)

CHIRP3_BILLING_NOTICE_TR = (
    "Önemli bilgilendirme: Google AI Pro aboneliği ile Google Cloud Text-to-Speech API faturalandırması "
    "tamamen ayrıdır. Google Cloud Chirp 3 HD aylık 1.000.000 karakter ücretsiz kota sunar (sonrası 1M karakter "
    "başına 30 USD). Yaver'in varsayılan yerel güvenlik sınırı 950.000 karakterdir. Yerel sayaç yalnızca bu "
    "cihazdaki Yaver kullanımını izler ve aynı Google Cloud projesini kullanan başka uygulamalar varsa hesap "
    "genelinde sıfır ücret garantisi vermez. Kullanıcı açık izni olmadan ücretli kullanıma geçilmez; sınır "
    "dolduğunda veya internet kesildiğinde otomatik olarak yerel Piper/Pocket sese geçilir."
)


class Chirp3Error(RuntimeError):
    """Chirp 3 HD API, ağ veya yapılandırma hatası (otomatik yerel sese dönüşü tetikler)."""


class Chirp3QuotaExceededError(Chirp3Error):
    """Aylık yerel karakter sınırı aşıldı ve ücretli kullanım izni kapalı."""


def current_billing_month(now_ts: float | None = None) -> str:
    dt = datetime.fromtimestamp(time.time() if now_ts is None else now_ts, tz=timezone.utc)
    return f"{dt.year:04d}-{dt.month:02d}"


def sanitize_chirp3_voice_id(voice_id: str) -> str:
    v = str(voice_id or "").strip()
    if re.fullmatch(r"tr-TR-Chirp3-HD-[A-Za-z0-9_-]{2,40}", v):
        return v
    # Kısa ad ("Charon", "Algenib" vb.) geldiyse tam kimliğe tamamla
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9_-]{1,30}", v):
        return f"tr-TR-Chirp3-HD-{v}"
    return CHIRP3_DEFAULT_VOICE


def clamp_speaking_rate(rate: float) -> float:
    """Chirp 3 HD desteklenen konuşma hızı aralığı: 0.25 – 2.0 (Yaver kaydırıcısı 0.7 – 1.4)."""
    try:
        r = float(rate)
    except (TypeError, ValueError):
        return 1.0
    return round(max(0.25, min(2.0, r)), 2)


def split_streaming_clauses(text: str, *, max_chunk_chars: int = 180) -> list[str]:
    """Düşük ilk-ses gecikmesi için Türkçe metni doğal cümle/yan cümle parçalarına böler."""
    clean = " ".join(str(text or "").split()).strip()
    if not clean:
        return []
    raw_sentences = [s.strip() for s in re.split(r"(?<=[.!?…])\s+", clean) if s.strip()]
    chunks: list[str] = []
    for sent in raw_sentences:
        if len(sent) <= max_chunk_chars:
            chunks.append(sent)
            continue
        # Uzun cümleyi virgül/noktalı virgül/iki nokta sınırlarından böl
        subparts = [p.strip() for p in re.split(r"(?<=[,;:])\s+", sent) if p.strip()]
        buf = ""
        for part in subparts:
            if not buf:
                buf = part
            elif len(buf) + 1 + len(part) <= max_chunk_chars:
                buf = f"{buf} {part}"
            else:
                chunks.append(buf)
                buf = part
        if buf:
            # Hâlâ çok uzunsa kelime sınırından böl
            while len(buf) > max_chunk_chars:
                cut = buf[:max_chunk_chars].rsplit(" ", 1)[0].strip()
                if not cut:
                    cut = buf[:max_chunk_chars]
                chunks.append(cut)
                buf = buf[len(cut):].strip()
            if buf:
                chunks.append(buf)
    return chunks


def _strip_wav_header(raw_audio: bytes) -> bytes:
    """Google Cloud LINEAR16 çıktısı 44 baytlık RIFF/WAV başlığı içerebilir; ham s16le PCM çıkar."""
    if len(raw_audio) >= 44 and raw_audio[:4] == b"RIFF" and raw_audio[8:12] == b"WAVE":
        # 'data' alt bloğunu bul
        idx = raw_audio.find(b"data")
        if 12 <= idx <= 256 and idx + 8 <= len(raw_audio):
            return raw_audio[idx + 8:]
        return raw_audio[44:]
    return raw_audio


class Chirp3QuotaStore:
    """Eşzamanlı istekler, yeniden denemeler ve ay değişiminde tutarlı SQLite (WAL 0600) karakter sayacı."""

    def __init__(
        self,
        db_path: Path | str,
        *,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self.path = Path(db_path)
        self.clock = clock
        self._lock = threading.RLock()
        self._init_db()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path), timeout=10.0, isolation_level=None)
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        return conn

    def _init_db(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        if self.path.is_symlink():
            raise ValueError("Chirp 3 sayaç veritabanı sembolik bağlantı olamaz.")
        fd = os.open(self.path, os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW, 0o600)
        os.close(fd)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        with self._lock, closing(self._connect()) as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS monthly_usage (
                    month TEXT PRIMARY KEY,
                    chars_used INTEGER NOT NULL DEFAULT 0,
                    requests_count INTEGER NOT NULL DEFAULT 0,
                    retries_count INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS usage_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    recorded_at TEXT NOT NULL,
                    month TEXT NOT NULL,
                    chars INTEGER NOT NULL,
                    voice TEXT NOT NULL,
                    attempt INTEGER NOT NULL DEFAULT 1,
                    outcome TEXT NOT NULL
                );
                """
            )

    def get_usage(self, *, monthly_limit: int = CHIRP3_DEFAULT_MONTHLY_LIMIT_CHARS) -> dict[str, Any]:
        month = current_billing_month(self.clock())
        limit = max(1_000, min(CHIRP3_OFFICIAL_FREE_TIER_CHARS * 10, int(monthly_limit)))
        with self._lock, closing(self._connect()) as conn:
            row = conn.execute(
                "SELECT chars_used, requests_count, retries_count, updated_at FROM monthly_usage WHERE month = ?",
                (month,),
            ).fetchone()
        used = int(row[0]) if row else 0
        reqs = int(row[1]) if row else 0
        retries = int(row[2]) if row else 0
        remaining = max(0, limit - used)
        pct = round(min(100.0, (used / float(limit)) * 100.0), 1) if limit > 0 else 100.0
        return {
            "month": month,
            "chars_used": used,
            "limit_chars": limit,
            "remaining_chars": remaining,
            "percent_used": pct,
            "official_free_tier_chars": CHIRP3_OFFICIAL_FREE_TIER_CHARS,
            "requests_count": reqs,
            "retries_count": retries,
            "updated_at": str(row[3]) if row else "",
            "limit_reached": used >= limit,
        }

    def reserve_chars(
        self,
        chars: int,
        *,
        voice: str,
        monthly_limit: int = CHIRP3_DEFAULT_MONTHLY_LIMIT_CHARS,
        allow_paid_overage: bool = False,
        attempt: int = 1,
    ) -> dict[str, Any]:
        """İstek gönderilmeden ÖNCE atomik (BEGIN IMMEDIATE) karakter rezervasyonu yapar.

        Eşzamanlı isteklerde yarış koşulunu önler; yeniden denemeleri ayrıca sayar.
        """
        n_chars = max(0, int(chars))
        month = current_billing_month(self.clock())
        limit = max(1_000, int(monthly_limit))
        now_iso = datetime.fromtimestamp(self.clock(), tz=timezone.utc).isoformat(timespec="seconds")
        with self._lock, closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                row = conn.execute(
                    "SELECT chars_used, requests_count, retries_count FROM monthly_usage WHERE month = ?",
                    (month,),
                ).fetchone()
                used = int(row[0]) if row else 0
                reqs = int(row[1]) if row else 0
                retries = int(row[2]) if row else 0
                if not allow_paid_overage and (used + n_chars) > limit:
                    conn.execute("ROLLBACK")
                    raise Chirp3QuotaExceededError(
                        f"Google Chirp 3 HD aylık yerel güvenlik sınırı doldu "
                        f"({used:,} / {limit:,} karakter · {month}). Ücretli kullanım izni kapalı olduğu "
                        f"için yerel sese geçildi."
                    )
                new_used = used + n_chars
                new_reqs = reqs + 1
                new_retries = retries + (1 if attempt > 1 else 0)
                conn.execute(
                    """
                    INSERT INTO monthly_usage (month, chars_used, requests_count, retries_count, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(month) DO UPDATE SET
                        chars_used = excluded.chars_used,
                        requests_count = excluded.requests_count,
                        retries_count = excluded.retries_count,
                        updated_at = excluded.updated_at
                    """,
                    (month, new_used, new_reqs, new_retries, now_iso),
                )
                conn.execute(
                    """
                    INSERT INTO usage_events (recorded_at, month, chars, voice, attempt, outcome)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (now_iso, month, n_chars, str(voice)[:64], int(attempt), "reserved"),
                )
                conn.execute(
                    "DELETE FROM usage_events WHERE id NOT IN "
                    "(SELECT id FROM usage_events ORDER BY id DESC LIMIT 400)"
                )
                conn.execute("COMMIT")
                return {
                    "month": month,
                    "chars_used": new_used,
                    "limit_chars": limit,
                    "remaining_chars": max(0, limit - new_used),
                }
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass
                raise

    def refund_untransmitted(self, chars: int, *, voice: str, reason: str = "network_not_sent") -> None:
        """İstek Google sunucusuna hiç ulaşmadan iptal/bağlantı hatası aldıysa rezervasyonu güvenli biçimde düzeltir."""
        n_chars = max(0, int(chars))
        if n_chars <= 0:
            return
        month = current_billing_month(self.clock())
        now_iso = datetime.fromtimestamp(self.clock(), tz=timezone.utc).isoformat(timespec="seconds")
        with self._lock, closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    UPDATE monthly_usage
                    SET chars_used = MAX(0, chars_used - ?), updated_at = ?
                    WHERE month = ?
                    """,
                    (n_chars, now_iso, month),
                )
                conn.execute(
                    """
                    INSERT INTO usage_events (recorded_at, month, chars, voice, attempt, outcome)
                    VALUES (?, ?, ?, ?, 1, ?)
                    """,
                    (now_iso, month, -n_chars, str(voice)[:64], f"refund:{reason[:48]}"),
                )
                conn.execute("COMMIT")
            except Exception:
                try:
                    conn.execute("ROLLBACK")
                except Exception:
                    pass


@dataclass
class Chirp3Credentials:
    api_key: str = ""
    bearer_token: str = ""
    project_id: str = ""
    auth_mode: str = "none"  # "api_key" | "service_account" | "none"


def _mint_service_account_token(sa_json_path: Path, *, timeout: float = 10.0) -> tuple[str, str]:
    """OpenSSL RS256 ile Google Cloud Service Account OAuth2 erişim belirteci alır (ek paket gerekmez)."""
    data = json.loads(sa_json_path.read_text(encoding="utf-8"))
    client_email = str(data.get("client_email") or "").strip()
    private_key = str(data.get("private_key") or "").strip()
    project_id = str(data.get("project_id") or "").strip()
    token_uri = str(data.get("token_uri") or CHIRP3_OAUTH_TOKEN_URL).strip()
    if not client_email or "BEGIN PRIVATE KEY" not in private_key:
        raise Chirp3Error("Google Cloud hizmet hesabı JSON dosyası geçersiz.")
    if not token_uri.startswith("https://"):
        raise Chirp3Error("Geçersiz OAuth2 belirteç adresi.")

    now = int(time.time())
    header = base64.urlsafe_b64encode(json.dumps({"alg": "RS256", "typ": "JWT"}).encode()).rstrip(b"=")
    claims = base64.urlsafe_b64encode(
        json.dumps({
            "iss": client_email,
            "scope": CHIRP3_OAUTH_SCOPE,
            "aud": token_uri,
            "iat": now,
            "exp": now + 3500,
        }).encode()
    ).rstrip(b"=")
    signing_input = header + b"." + claims

    with tempfile.TemporaryDirectory(prefix="yaver-gcp-jwt-") as td:
        os.chmod(td, 0o700)
        key_p = Path(td) / "sa.pem"
        msg_p = Path(td) / "jwt.in"
        sig_p = Path(td) / "jwt.sig"
        fd = os.open(key_p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(private_key)
        msg_p.write_bytes(signing_input)
        res = subprocess.run(
            ["openssl", "dgst", "-sha256", "-sign", str(key_p), "-out", str(sig_p), str(msg_p)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )
        if res.returncode != 0 or not sig_p.is_file():
            raise Chirp3Error("Google Cloud OAuth2 JWT imzalanamadı.")
        sig_b64 = base64.urlsafe_b64encode(sig_p.read_bytes()).rstrip(b"=")

    assertion = (signing_input + b"." + sig_b64).decode("ascii")
    body = f"grant_type=urn%3Aietf%3Aparams%3Aoauth%3Agrant-type%3Ajwt-bearer&assertion={assertion}".encode("ascii")
    req = Request(
        token_uri,
        data=body,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    with urlopen(req, timeout=timeout) as resp:
        tok_data = json.loads(resp.read(65536).decode("utf-8"))
    token = str(tok_data.get("access_token") or "").strip()
    if not token:
        raise Chirp3Error("Google Cloud OAuth2 erişim belirteci alınamadı.")
    return token, project_id


def resolve_chirp3_credentials(
    *,
    secret_store=None,
    service_account_path: str = "",
) -> Chirp3Credentials:
    """Güvenli depodan (KWallet/secret-tool) API anahtarını veya isteğe bağlı hizmet hesabını çözer."""
    api_key = ""
    try:
        from ..credentials import SecretStore
        store = secret_store or SecretStore()
        api_key = str(store.get("google-cloud-tts") or "").strip()
    except Exception:
        api_key = ""
    if api_key:
        return Chirp3Credentials(api_key=api_key, auth_mode="api_key")

    sa_raw = str(service_account_path or os.environ.get("GOOGLE_APPLICATION_CREDENTIALS") or "").strip()
    if sa_raw:
        sa_p = Path(sa_raw).expanduser()
        if sa_p.is_file() and not sa_p.is_symlink():
            token, proj = _mint_service_account_token(sa_p)
            return Chirp3Credentials(bearer_token=token, project_id=proj, auth_mode="service_account")

    return Chirp3Credentials(auth_mode="none")


class GoogleChirp3TTSClient:
    """Google Cloud Text-to-Speech Chirp 3 HD istemcisi (keşif, akışlı sentez, kota koruması)."""

    def __init__(
        self,
        quota_store: Chirp3QuotaStore,
        *,
        credentials_provider: Callable[[], Chirp3Credentials] | None = None,
        http_requester: Callable[..., dict[str, Any]] | None = None,
        monthly_limit: int = CHIRP3_DEFAULT_MONTHLY_LIMIT_CHARS,
        allow_paid_overage: bool = False,
        api_base: str = CHIRP3_API_BASE,
    ) -> None:
        self.quota_store = quota_store
        self.credentials_provider = credentials_provider or resolve_chirp3_credentials
        self.http_requester = http_requester or self._default_http_json
        self.monthly_limit = max(1_000, int(monthly_limit))
        self.allow_paid_overage = bool(allow_paid_overage)
        self.api_base = str(api_base or CHIRP3_API_BASE).rstrip("/")

    @staticmethod
    def _auth_headers(creds: Chirp3Credentials) -> dict[str, str]:
        if creds.auth_mode == "api_key" and creds.api_key:
            return {"X-Goog-Api-Key": creds.api_key}
        if creds.auth_mode == "service_account" and creds.bearer_token:
            headers = {"Authorization": f"Bearer {creds.bearer_token}"}
            if creds.project_id:
                headers["X-Goog-User-Project"] = creds.project_id
            return headers
        raise Chirp3Error("Google Cloud TTS kimlik bilgisi yapılandırılmamış.")

    @staticmethod
    def _default_http_json(
        url: str,
        *,
        method: str = "GET",
        headers: dict[str, str] | None = None,
        payload: dict[str, Any] | None = None,
        timeout: float = 15.0,
    ) -> dict[str, Any]:
        req_headers = {
            "User-Agent": "Yaver-Linux/chirp3-tts",
            "Accept": "application/json",
            **(headers or {}),
        }
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            req_headers["Content-Type"] = "application/json; charset=utf-8"
        req = Request(url, data=data, headers=req_headers, method=method)
        try:
            with urlopen(req, timeout=timeout) as resp:
                raw = resp.read(16 * 1024 * 1024)
            return json.loads(raw.decode("utf-8"))
        except HTTPError as exc:
            body = ""
            try:
                body = exc.read(1024).decode("utf-8", "replace")
            except Exception:
                pass
            if exc.code in (401, 403):
                raise Chirp3Error(f"Google Cloud TTS kimlik doğrulaması veya faturalandırma reddedildi (HTTP {exc.code}).") from None
            if exc.code == 429:
                raise Chirp3QuotaExceededError("Google Cloud TTS API kota/hız sınırına ulaşıldı (HTTP 429).") from None
            raise Chirp3Error(f"Google Cloud TTS API hatası (HTTP {exc.code}): {body[:180]}") from None
        except (URLError, TimeoutError, OSError) as exc:
            raise Chirp3Error(f"Google Cloud TTS bağlantı hatası: {exc}") from None

    def discover_turkish_male_voices(self, *, timeout: float = 8.0) -> list[dict[str, str]]:
        """Google Cloud API üzerinden Türkçe erkek Chirp 3 HD seslerini keşfeder; erişilemezse katalog döner."""
        curated_by_id = {v["id"]: dict(v) for v in CURATED_TR_MALE_VOICES}
        try:
            creds = self.credentials_provider()
            headers = self._auth_headers(creds)
            data = self.http_requester(
                f"{self.api_base}/voices?languageCode=tr-TR",
                method="GET",
                headers=headers,
                timeout=timeout,
            )
            discovered: list[dict[str, str]] = []
            seen: set[str] = set()
            for item in (data.get("voices") or []):
                if not isinstance(item, dict):
                    continue
                vname = str(item.get("name") or "").strip()
                gender = str(item.get("ssmlGender") or "").upper()
                langs = [str(x) for x in (item.get("languageCodes") or [])]
                if "Chirp3-HD" not in vname:
                    continue
                if "tr-TR" not in langs and not vname.startswith("tr-TR-"):
                    continue
                if gender and gender != "MALE":
                    continue
                short = vname.rsplit("-", 1)[-1]
                curated = curated_by_id.get(vname)
                label = curated["label"] if curated else f"{short} · Erkek · Google Chirp 3 HD"
                discovered.append({"id": vname, "name": short, "label": label, "gender": "MALE", "source": "api"})
                seen.add(vname)
            if discovered:
                # Önerilen sesleri (Charon, Algenib, Orus, Fenrir, Umbriel) üstte sırala
                priority = {v["id"]: idx for idx, v in enumerate(CURATED_TR_MALE_VOICES)}
                discovered.sort(key=lambda r: (priority.get(r["id"], 999), r["name"]))
                return discovered
        except Exception:
            pass
        return [dict(v, source="catalog") for v in CURATED_TR_MALE_VOICES]

    def _synthesize_chunk_grpc(
        self,
        chunk_text: str,
        *,
        voice_id: str,
        speaking_rate: float,
    ) -> tuple[bytes, int] | None:
        """İsteğe bağlı resmî `google-cloud-texttospeech` gRPC StreamingSynthesize yolu."""
        try:
            from google.cloud import texttospeech  # type: ignore[import-not-found]
        except ImportError:
            return None
        try:
            client = texttospeech.TextToSpeechClient()
            streaming_config = texttospeech.StreamingSynthesizeConfig(
                voice=texttospeech.VoiceSelectionParams(language_code="tr-TR", name=voice_id),
                streaming_audio_config=texttospeech.StreamingAudioConfig(
                    audio_encoding=texttospeech.AudioEncoding.PCM,
                    sample_rate_hertz=CHIRP3_SAMPLE_RATE,
                    speaking_rate=speaking_rate,
                ),
            )

            def _reqs():
                yield texttospeech.StreamingSynthesizeRequest(streaming_config=streaming_config)
                yield texttospeech.StreamingSynthesizeRequest(
                    input=texttospeech.StreamingSynthesisInput(text=chunk_text)
                )

            pcm_parts = [resp.audio_content for resp in client.streaming_synthesize(requests=_reqs()) if resp.audio_content]
            if pcm_parts:
                return b"".join(pcm_parts), CHIRP3_SAMPLE_RATE
        except Exception:
            return None
        return None

    def _synthesize_single_clause(
        self,
        clause: str,
        *,
        voice_id: str,
        speaking_rate: float,
        timeout: float = 15.0,
        max_retries: int = 1,
    ) -> tuple[bytes, int]:
        creds = self.credentials_provider()
        headers = self._auth_headers(creds)
        char_count = len(clause)
        last_exc: Exception | None = None

        for attempt in range(1, max_retries + 2):
            self.quota_store.reserve_chars(
                char_count,
                voice=voice_id,
                monthly_limit=self.monthly_limit,
                allow_paid_overage=self.allow_paid_overage,
                attempt=attempt,
            )
            # Eğer Service Account + google-cloud-texttospeech kuruluysa gerçek gRPC StreamingSynthesize dene
            if creds.auth_mode == "service_account" and self.http_requester == self._default_http_json:
                grpc_res = self._synthesize_chunk_grpc(clause, voice_id=voice_id, speaking_rate=speaking_rate)
                if grpc_res is not None:
                    return grpc_res

            payload = {
                "input": {"text": clause},
                "voice": {
                    "languageCode": "tr-TR",
                    "name": voice_id,
                },
                "audioConfig": {
                    "audioEncoding": "LINEAR16",
                    "sampleRateHertz": CHIRP3_SAMPLE_RATE,
                    "speakingRate": speaking_rate,
                },
            }
            try:
                resp = self.http_requester(
                    f"{self.api_base}/text:synthesize",
                    method="POST",
                    headers=headers,
                    payload=payload,
                    timeout=timeout,
                )
                audio_b64 = str(resp.get("audioContent") or "").strip()
                if not audio_b64:
                    raise Chirp3Error("Google Cloud TTS boş ses verisi döndürdü.")
                raw_audio = base64.b64decode(audio_b64, validate=True)
                pcm = _strip_wav_header(raw_audio)
                if not pcm:
                    raise Chirp3Error("Google Cloud TTS çözümlenen PCM verisi boş.")
                return pcm, CHIRP3_SAMPLE_RATE
            except Chirp3QuotaExceededError:
                raise
            except Chirp3Error as exc:
                last_exc = exc
                # Bağlantı hiç kurulamadıysa yalnızca o durumda sayacı geri al;
                # sunucu yanıtı alındıysa yeniden denemede çifte koruma için sayacı tut!
                if "bağlantı hatası" in str(exc).lower():
                    self.quota_store.refund_untransmitted(char_count, voice=voice_id, reason="connect_fail")
                if attempt <= max_retries and "HTTP 5" in str(exc):
                    time.sleep(0.25)
                    continue
                raise
        raise last_exc or Chirp3Error("Google Chirp 3 HD ses sentezi başarısız.")

    def synthesize_stream(
        self,
        text: str,
        *,
        voice_id: str = CHIRP3_DEFAULT_VOICE,
        speaking_rate: float = 1.0,
        cancel_event: threading.Event | None = None,
    ) -> Iterator[tuple[bytes, int, str]]:
        """Metni temizler (ham JSON/araç çıktısı seslendirilmez) ve düşük gecikmeyle parça parça üretir."""
        clean = spoken_text(text)
        if not clean:
            return
        vid = sanitize_chirp3_voice_id(voice_id)
        rate = clamp_speaking_rate(speaking_rate)
        clauses = split_streaming_clauses(clean)
        for clause in clauses:
            if cancel_event is not None and cancel_event.is_set():
                return
            pcm, sr = self._synthesize_single_clause(clause, voice_id=vid, speaking_rate=rate)
            if cancel_event is not None and cancel_event.is_set():
                return
            yield pcm, sr, clause

    def synthesize(
        self,
        text: str,
        *,
        voice_id: str = CHIRP3_DEFAULT_VOICE,
        speaking_rate: float = 1.0,
        cancel_event: threading.Event | None = None,
    ) -> tuple[bytes, int]:
        """Tam metni akışlı parçalardan birleştirip (pcm, sample_rate) döndürür."""
        parts: list[bytes] = []
        sr = CHIRP3_SAMPLE_RATE
        for pcm, sample_rate, _clause in self.synthesize_stream(
            text,
            voice_id=voice_id,
            speaking_rate=speaking_rate,
            cancel_event=cancel_event,
        ):
            parts.append(pcm)
            sr = sample_rate
        if not parts:
            raise Chirp3Error("Seslendirilecek geçerli metin üretilemedi.")
        return b"".join(parts), sr
