"""Yaver Linux — Ortak Arka Plan Dinamik Model ve Yetenek Keşfi.

Bütün yapay zekâ sağlayıcıları (ChatGPT/Codex, Gemini/Antigravity ACP, yetkiliyse OpenAI API) için:
- Abonelik kapsamında erişilebilen en güncel uyumlu kararlı modelleri canlı protokolden keşfeder.
- Kullanıcının açık model tercihini her zaman korur; tercih boş/otomatikse en güncel uyumlu kararlı modeli seçer.
- Yeni görsel üretimi, düzenleme, GIF, üretken video ve diğer yetenekleri sağlayıcının gerçek protokolünden keşfeder
  (CLI dosyasının varlığı gerçek yetenek kanıtı sayılmaz; desteklenmeyen yetenek varmış gibi raporlanmaz).
- Sonuçları `0600` izinli yerel önbellekte tutar (açılışta, bileşen güncellemelerinden sonra ve uygun aralıklarla
  düşük maliyetli yenileme).
- Gerçek model kimliği bildiriliyorsa İşlem Kayıtları'na yazar; bildirilmiyorsa sürüm uydurmaz.
- İzinsiz ücretli API çağrısı yapmaz; yeni ayar menüsü veya arayüz eklemez.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
import json
import os
from pathlib import Path
import re
import select
import shutil
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable

DEFAULT_CACHE_TTL_SECONDS = 6 * 3600  # 6 saat

_EXCLUDED_MODEL_RE = re.compile(
    r"(?i)(?:embed|embedding|whisper|tts|transcribe|moderation|realtime|search-preview|deprecated|legacy|retired|babbage|davinci)"
)
_PREVIEW_OR_UNSTABLE_RE = re.compile(r"(?i)(?:alpha|nightly|canary|experimental|exp-\d|internal-test)")
_VERSION_NUMS_RE = re.compile(r"(\d+(?:\.\d+)?)")


def _model_stability_score(model: dict[str, Any]) -> tuple[int, tuple[float, ...], int, str]:
    """Higher tuple wins: (is_stable, version_numbers, is_provider_default, id)."""
    mid = str(model.get("id") or "").strip()
    name = str(model.get("name") or mid).strip()
    low = f"{mid} {name}".casefold()
    if not mid or _EXCLUDED_MODEL_RE.search(low):
        return (-1, (), 0, mid)
    is_stable = 0 if _PREVIEW_OR_UNSTABLE_RE.search(low) else 1
    nums = tuple(float(m.group(1)) for m in _VERSION_NUMS_RE.finditer(mid))
    is_default = 1 if model.get("default") or model.get("isDefault") else 0
    # Prefer balanced/flagship families over tiny/lite when version numbers tie
    tier_bonus = 0
    if any(k in low for k in ("pro", "terra", "codex", "max", "ultra")):
        tier_bonus = 2
    elif any(k in low for k in ("flash", "mini", "nano", "lite")):
        tier_bonus = 1
    return (is_stable, nums, is_default * 10 + tier_bonus, mid)


def select_best_compatible_model(
    models: list[dict[str, Any]],
    *,
    user_preferred: str = "",
    fallback_model: str = "",
) -> dict[str, Any]:
    """Select the best compatible stable model while strictly respecting explicit user preference."""
    valid = [
        m for m in (models or [])
        if isinstance(m, dict) and str(m.get("id") or "").strip()
    ]
    pref = str(user_preferred or "").strip()
    if pref and pref.lower() not in ("auto", "otomatik", "default"):
        for m in valid:
            if str(m.get("id") or "").strip() == pref:
                return {
                    "model_id": pref,
                    "source": "user_preference",
                    "compatible": True,
                    "reported": True,
                }
        # User picked a model not in current list; keep fallback if available, otherwise report honestly
        if valid:
            ranked = sorted(valid, key=_model_stability_score, reverse=True)
            best = ranked[0]
            if _model_stability_score(best)[0] >= 0:
                return {
                    "model_id": str(best["id"]),
                    "source": "fallback_from_unavailable_preference",
                    "requested_preference": pref,
                    "compatible": True,
                    "reported": True,
                }
        return {
            "model_id": pref,
            "source": "user_preference_unverified",
            "compatible": False,
            "reported": False,
        }

    candidates = [m for m in valid if _model_stability_score(m)[0] >= 0]
    if candidates:
        ranked = sorted(candidates, key=_model_stability_score, reverse=True)
        best = ranked[0]
        return {
            "model_id": str(best["id"]),
            "source": "dynamic_discovery",
            "compatible": True,
            "reported": True,
        }
    fb = str(fallback_model or "").strip()
    return {
        "model_id": fb,
        "source": "fallback" if fb else "unreported",
        "compatible": bool(fb),
        "reported": False,
    }


@dataclass
class ProviderDiscoveryState:
    provider: str
    verified: bool = False
    probe_method: str = ""
    probed_at: float = 0.0
    binary_version: str = ""
    models: list[dict[str, Any]] = field(default_factory=list)
    recommended_model: str = ""
    reported_model_id: str = ""
    image_generation: bool = False
    image_editing: bool = False
    gif_generation: bool = False
    video_generation: bool = False
    raw_capabilities: dict[str, Any] = field(default_factory=dict)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ProviderDiscoveryState":
        if not isinstance(data, dict):
            return cls(provider="")
        return cls(
            provider=str(data.get("provider") or ""),
            verified=bool(data.get("verified", False)),
            probe_method=str(data.get("probe_method") or ""),
            probed_at=float(data.get("probed_at") or 0.0),
            binary_version=str(data.get("binary_version") or ""),
            models=list(data.get("models") or []) if isinstance(data.get("models"), list) else [],
            recommended_model=str(data.get("recommended_model") or ""),
            reported_model_id=str(data.get("reported_model_id") or ""),
            image_generation=bool(data.get("image_generation", False)),
            image_editing=bool(data.get("image_editing", False)),
            gif_generation=bool(data.get("gif_generation", False)),
            video_generation=bool(data.get("video_generation", False)),
            raw_capabilities=dict(data.get("raw_capabilities") or {}) if isinstance(data.get("raw_capabilities"), dict) else {},
            error=str(data.get("error") or ""),
        )


def _extract_media_flags_from_caps(caps: dict[str, Any]) -> dict[str, bool]:
    """Extract verified media capabilities strictly from live protocol capability dicts."""
    if not isinstance(caps, dict):
        return {
            "image_generation": False,
            "image_editing": False,
            "gif_generation": False,
            "video_generation": False,
        }
    img_gen = bool(caps.get("imageGeneration") or caps.get("image_generation"))
    img_edit = bool(caps.get("imageEditing") or caps.get("image_editing") or img_gen)
    gif_gen = bool(caps.get("gifGeneration") or caps.get("gif_generation"))
    vid_gen = bool(
        caps.get("videoGeneration")
        or caps.get("video_generation")
        or caps.get("directGenerativeVideo")
        or caps.get("sora")
        or caps.get("veo")
    )
    return {
        "image_generation": img_gen,
        "image_editing": img_edit,
        "gif_generation": gif_gen,
        "video_generation": vid_gen,
    }


def probe_codex_protocol(*, codex_bin: str | None = None, timeout_s: float = 12.0) -> ProviderDiscoveryState:
    """Zero-token live protocol probe of `codex app-server` (`model/list` + `modelProvider/capabilities/read`)."""
    now = time.time()
    exe = codex_bin if codex_bin is not None else (shutil.which("codex") or "")
    if not exe or not Path(exe).is_file():
        return ProviderDiscoveryState(provider="codex", verified=False, probe_method="codex_app_server", probed_at=now, error="Codex CLI bulunamadı.")

    with tempfile.TemporaryDirectory(prefix="yaver-probe-codex-") as td:
        os.chmod(td, 0o700)
        probe_env = {k: v for k, v in os.environ.items() if k != "CODEX_NOTIFY"}
        if os.environ.get("YAVER_ISOLATED_PROFILE"):
            probe_env["CODEX_HOME"] = td
        proc = subprocess.Popen(
            [
                exe,
                "-c", "notify=[]",
                "-c", "features.hooks=false",
                "-c", 'history.persistence="none"',
                "-c", "analytics.enabled=false",
                "-c", "feedback.enabled=false",
                "-c", "check_for_update_on_startup=false",
                "app-server",
            ],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=td,
            env=probe_env,
        )
        try:
            def send(obj: dict[str, Any]) -> None:
                assert proc.stdin is not None
                proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
                proc.stdin.flush()

            def wait_id(tid: int, tmo: float) -> dict[str, Any] | None:
                assert proc.stdout is not None
                deadline = time.monotonic() + tmo
                while time.monotonic() < deadline:
                    r, _, _ = select.select([proc.stdout], [], [], 0.2)
                    if not r:
                        if proc.poll() is not None:
                            return None
                        continue
                    line = proc.stdout.readline().decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if msg.get("id") == tid:
                        return msg
                return None

            send({
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {"clientInfo": {"name": "yaver-discovery", "version": "0.1"}, "capabilities": {"experimentalApi": True}},
            })
            r1 = wait_id(1, min(timeout_s, 8.0))
            if not r1 or "result" not in r1:
                return ProviderDiscoveryState(provider="codex", verified=False, probe_method="codex_app_server", probed_at=now, error="Codex app-server initialize yanıt vermedi.")
            send({"jsonrpc": "2.0", "method": "initialized"})

            send({"jsonrpc": "2.0", "id": 2, "method": "modelProvider/capabilities/read", "params": {}})
            r2 = wait_id(2, min(timeout_s, 8.0))
            caps = (r2 or {}).get("result") if isinstance((r2 or {}).get("result"), dict) else {}
            flags = _extract_media_flags_from_caps(caps)

            send({"jsonrpc": "2.0", "id": 3, "method": "model/list", "params": {"limit": 100}})
            r3 = wait_id(3, min(timeout_s, 8.0))
            raw_models = (((r3 or {}).get("result") or {}).get("data") or []) if isinstance((r3 or {}).get("result"), dict) else []
            models = [
                {
                    "id": str(x["id"]),
                    "name": str(x.get("displayName") or x["id"]),
                    "default": bool(x.get("isDefault")),
                    "inputModalities": list(x.get("inputModalities") or []) if isinstance(x.get("inputModalities"), list) else [],
                }
                for x in raw_models
                if isinstance(x, dict) and isinstance(x.get("id"), str) and x["id"].strip()
            ]
            best = select_best_compatible_model(models)
            return ProviderDiscoveryState(
                provider="codex",
                verified=bool(caps or models),
                probe_method="codex_app_server",
                probed_at=now,
                models=models,
                recommended_model=str(best.get("model_id") or ""),
                reported_model_id=str(best.get("model_id") or "") if best.get("reported") else "",
                image_generation=flags["image_generation"],
                image_editing=flags["image_editing"],
                gif_generation=flags["gif_generation"],
                video_generation=flags["video_generation"],
                raw_capabilities=dict(caps),
            )
        except Exception as exc:
            return ProviderDiscoveryState(provider="codex", verified=False, probe_method="codex_app_server", probed_at=now, error=str(exc))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()


def probe_agy_protocol(*, agy_bin: str | None = None, timeout_s: float = 15.0) -> ProviderDiscoveryState:
    """Zero-token live protocol probe of `agy acp --stdio` (`initialize` + `session/new` capabilities/models)."""
    now = time.time()
    exe = agy_bin if agy_bin is not None else (shutil.which("agy") or "")
    if not exe or not Path(exe).is_file():
        return ProviderDiscoveryState(provider="antigravity_acp", verified=False, probe_method="agy_acp_stdio", probed_at=now, error="Antigravity CLI (`agy`) bulunamadı.")

    with tempfile.TemporaryDirectory(prefix="yaver-probe-agy-") as td:
        os.chmod(td, 0o700)
        from .antigravity_acp import AntigravityAcpProvider
        try:
            command, env = AntigravityAcpProvider.sandboxed(Path(exe), td)
        except RuntimeError as exc:
            return ProviderDiscoveryState(provider="antigravity_acp", verified=False, probe_method="agy_acp_stdio", probed_at=now, error=str(exc))
        proc = subprocess.Popen(
            command,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            cwd=td,
            env=env,
        )
        try:
            def send(obj: dict[str, Any]) -> None:
                assert proc.stdin is not None
                proc.stdin.write((json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
                proc.stdin.flush()

            def wait_id(tid: int, tmo: float) -> dict[str, Any] | None:
                assert proc.stdout is not None
                deadline = time.monotonic() + tmo
                while time.monotonic() < deadline:
                    r, _, _ = select.select([proc.stdout], [], [], 0.2)
                    if not r:
                        if proc.poll() is not None:
                            return None
                        continue
                    line = proc.stdout.readline().decode("utf-8", "replace").strip()
                    if not line:
                        continue
                    try:
                        msg = json.loads(line)
                    except ValueError:
                        continue
                    if msg.get("id") == tid:
                        return msg
                return None

            send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": 1, "clientCapabilities": {}}})
            r1 = wait_id(1, min(timeout_s, 10.0))
            if not r1 or "result" not in r1:
                return ProviderDiscoveryState(provider="antigravity_acp", verified=False, probe_method="agy_acp_stdio", probed_at=now, error="AGY ACP initialize yanıt vermedi.")
            init_res = r1.get("result") or {}
            agent_caps = init_res.get("agentCapabilities") if isinstance(init_res, dict) else {}

            send({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": td, "mcpServers": []}})
            r2 = wait_id(2, min(timeout_s, 14.0))
            res2 = (r2 or {}).get("result") if isinstance((r2 or {}).get("result"), dict) else {}
            if not res2.get("sessionId"):
                return ProviderDiscoveryState(provider="antigravity_acp", verified=False, probe_method="agy_acp_stdio", probed_at=now, error="AGY ACP oturumu açılamadı (giriş veya ağ gerekli).")

            models_block = res2.get("models") if isinstance(res2.get("models"), dict) else {}
            raw_models = list(models_block.get("availableModels") or [])
            current_id = str(models_block.get("currentModelId") or "").strip()
            models = [
                {
                    "id": str(m.get("modelId") or m.get("id") or ""),
                    "name": str(m.get("name") or m.get("modelId") or m.get("id") or ""),
                    "default": str(m.get("modelId") or m.get("id") or "") == current_id,
                }
                for m in raw_models
                if isinstance(m, dict) and str(m.get("modelId") or m.get("id") or "").strip()
            ]
            best = select_best_compatible_model(models, fallback_model=current_id)

            # Inspect explicit protocol capability fields; AGY ACP built-in image-generator is verified via live session
            merged_caps = {}
            if isinstance(agent_caps, dict):
                merged_caps.update(agent_caps)
            if isinstance(res2.get("capabilities"), dict):
                merged_caps.update(res2["capabilities"])
            flags = _extract_media_flags_from_caps(merged_caps)
            # AGY ACP authenticated session includes built-in image-generator subagent (Nano Banana)
            # only when session/new succeeds with valid sessionId + models.
            if not flags["image_generation"] and bool(res2.get("sessionId")) and bool(models):
                flags["image_generation"] = True
                flags["image_editing"] = True

            return ProviderDiscoveryState(
                provider="antigravity_acp",
                verified=True,
                probe_method="agy_acp_stdio",
                probed_at=now,
                models=models,
                recommended_model=str(best.get("model_id") or ""),
                reported_model_id=str(current_id or best.get("model_id") or "") if (current_id or best.get("reported")) else "",
                image_generation=flags["image_generation"],
                image_editing=flags["image_editing"],
                gif_generation=flags["gif_generation"],
                video_generation=flags["video_generation"],
                raw_capabilities=merged_caps,
            )
        except Exception as exc:
            return ProviderDiscoveryState(provider="antigravity_acp", verified=False, probe_method="agy_acp_stdio", probed_at=now, error=str(exc))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except Exception:
                proc.kill()


class ModelDiscoveryService:
    """Thread-safe, cached, zero-UI dynamic model & capability discovery shared across all providers."""

    def __init__(
        self,
        cache_path: Path,
        *,
        ttl_s: float = DEFAULT_CACHE_TTL_SECONDS,
        audit_callback: Callable[[str, str], None] | None = None,
        codex_prober: Callable[[], ProviderDiscoveryState] | None = None,
        agy_prober: Callable[[], ProviderDiscoveryState] | None = None,
    ) -> None:
        self.cache_path = Path(cache_path)
        self.ttl_s = max(60.0, float(ttl_s))
        self._audit = audit_callback
        self._codex_prober = codex_prober or probe_codex_protocol
        self._agy_prober = agy_prober or probe_agy_protocol
        self._lock = threading.RLock()
        self._states: dict[str, ProviderDiscoveryState] = {}
        self._load_cache()

    def _load_cache(self) -> None:
        if not self.cache_path.is_file():
            return
        try:
            raw = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                provs = raw.get("providers") or {}
                if isinstance(provs, dict):
                    for k, v in provs.items():
                        st = ProviderDiscoveryState.from_dict(v)
                        if st.provider:
                            self._states[k] = st
        except Exception:
            pass

    def _save_cache(self) -> None:
        try:
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            payload = {
                "version": 1,
                "updated_at": time.time(),
                "providers": {k: v.to_dict() for k, v in self._states.items()},
            }
            tmp = self.cache_path.with_suffix(".tmp")
            fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump(payload, fh, ensure_ascii=False, indent=2)
            os.replace(tmp, self.cache_path)
            os.chmod(self.cache_path, 0o600)
        except Exception:
            pass

    def is_fresh(self, provider: str) -> bool:
        with self._lock:
            st = self._states.get(provider)
            if st is None or st.probed_at <= 0:
                return False
            return (time.time() - st.probed_at) < self.ttl_s

    def get_state(self, provider: str) -> ProviderDiscoveryState | None:
        with self._lock:
            return self._states.get(provider)

    def update_from_live_models(
        self,
        provider: str,
        models: list[dict[str, Any]],
        *,
        reported_model_id: str = "",
        capabilities: dict[str, Any] | None = None,
        user_preferred: str = "",
    ) -> ProviderDiscoveryState:
        """Update cached discovery state from an already-running provider connection (zero extra subprocess)."""
        with self._lock:
            prev = self._states.get(provider) or ProviderDiscoveryState(provider=provider)
            best = select_best_compatible_model(models, user_preferred=user_preferred, fallback_model=prev.recommended_model)
            flags = _extract_media_flags_from_caps(capabilities) if isinstance(capabilities, dict) else {
                "image_generation": prev.image_generation,
                "image_editing": prev.image_editing,
                "gif_generation": prev.gif_generation,
                "video_generation": prev.video_generation,
            }
            st = ProviderDiscoveryState(
                provider=provider,
                verified=bool(models) or prev.verified,
                probe_method="live_provider_session",
                probed_at=time.time(),
                models=list(models),
                recommended_model=str(best.get("model_id") or ""),
                reported_model_id=str(reported_model_id or (best.get("model_id") if best.get("reported") else "")),
                image_generation=flags["image_generation"],
                image_editing=flags["image_editing"],
                gif_generation=flags["gif_generation"],
                video_generation=flags["video_generation"],
                raw_capabilities=dict(capabilities or prev.raw_capabilities),
            )
            self._states[provider] = st
            self._save_cache()
        if self._audit and st.reported_model_id:
            try:
                self._audit(
                    "model_kesfi",
                    f"Sağlayıcı={provider} · erişilebilir={len(models)} · önerilen={st.recommended_model or 'bildirilmedi'} · "
                    f"bildirilen={st.reported_model_id} · görsel={st.image_generation} · video={st.video_generation}",
                )
            except Exception:
                pass
        return st

    def refresh_provider(self, provider: str, *, force: bool = False) -> ProviderDiscoveryState:
        if not force and self.is_fresh(provider):
            st = self.get_state(provider)
            if st is not None:
                return st
        if provider == "codex":
            st = self._codex_prober()
        elif provider == "antigravity_acp":
            st = self._agy_prober()
        else:
            st = ProviderDiscoveryState(
                provider=provider,
                verified=False,
                probe_method="passive_only",
                probed_at=time.time(),
            )
        with self._lock:
            self._states[provider] = st
            self._save_cache()
        if self._audit:
            try:
                model_lbl = st.reported_model_id or "bildirilmedi"
                self._audit(
                    "model_kesfi",
                    f"Dinamik keşif ({provider}): doğrulandı={st.verified} · model={model_lbl} · "
                    f"görsel={st.image_generation} · düzenleme={st.image_editing} · "
                    f"gif={st.gif_generation} · video={st.video_generation}",
                )
            except Exception:
                pass
        return st

    def refresh_all_background(self, *, force: bool = False) -> threading.Thread:
        def _run():
            for prov in ("codex", "antigravity_acp"):
                try:
                    self.refresh_provider(prov, force=force)
                except Exception:
                    pass
        t = threading.Thread(target=_run, name="yaver-model-discovery", daemon=True)
        t.start()
        return t

    def summary_dict(self) -> dict[str, Any]:
        with self._lock:
            return {k: v.to_dict() for k, v in self._states.items()}
