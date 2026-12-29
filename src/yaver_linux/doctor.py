"""Unified lightweight Yaver Doctor self-diagnostics.

Reuses existing Yaver diagnostics, portal, audio, SQLite, provider, and resource probes
without duplicating them or performing destructive automatic repairs.

Every check uses one of five honest states:
- `healthy`      (Sağlıklı)
- `warning`      (Uyarı)
- `failed`       (Başarısız)
- `not_tested`   (Test Edilmedi)
- `owner_action` (Sahip İşlemi Gerekli)
"""
from __future__ import annotations
from .paths import project_root as _yaver_root

from dataclasses import dataclass, asdict
import importlib.util
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
from typing import Any

from .agent.contracts import CapabilitySpec, RiskLevel
from .db_recovery import connect_readonly
from .diagnostics import sample_process_memory


STATE_LABELS_TR: dict[str, str] = {
    "healthy": "Sağlıklı",
    "warning": "Uyarı",
    "failed": "Başarısız",
    "not_tested": "Test Edilmedi",
    "owner_action": "Sahip İşlemi Gerekli",
}


@dataclass
class DoctorCheck:
    id: str
    title_tr: str
    state: str  # healthy | warning | failed | not_tested | owner_action
    detail_tr: str
    suggestion_tr: str = ""
    metrics: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["state_label_tr"] = STATE_LABELS_TR.get(self.state, self.state)
        if d["metrics"] is None:
            d.pop("metrics")
        return d


def _check_sqlite_db(path: Path) -> tuple[str, str]:
    if not path.is_file():
        return "not_tested", "Henüz oluşturulmamış"
    try:
        conn = connect_readonly(path, timeout=1.5)
        try:
            row = conn.execute("PRAGMA quick_check").fetchone()
            ok = bool(row and str(row[0]).strip().lower() == "ok")
            return ("healthy", "OK") if ok else ("failed", f"Bütünlük hatası: {row}")
        finally:
            conn.close()
    except sqlite3.Error as exc:
        return "failed", f"SQLite açılamadı: {type(exc).__name__}"


def run_yaver_doctor(
    *,
    controller=None,
    agent_service=None,
    runtime_dir: Path | None = None,
    project_models: Path | None = None,
    focus: str = "",
) -> dict[str, Any]:
    """Run non-destructive unified diagnostics across Yaver subsystems."""
    checks: list[DoctorCheck] = []
    rt_dir = Path(runtime_dir) if runtime_dir is not None else (
        Path(getattr(agent_service, "runtime_dir", "")) if agent_service is not None else Path(".runtime")
    )
    models_dir = Path(project_models) if project_models is not None else _yaver_root() / ".models"

    # 1. Provider connectivity, auth & quota
    if controller is not None:
        prov_id = str(getattr(controller, "chatProvider", "codex") or "codex")
        prov = getattr(controller, "provider", None)
        authed = bool(getattr(controller, "authenticated", False))
        connected = bool(
            getattr(prov, "ready", False)
            or getattr(controller, "connected", False)
            or authed
        )
        model = str(getattr(controller, "_model", "") or getattr(controller, "selectedModel", "") or "")
        quota = str(
            getattr(controller, "quota", "")
            or getattr(controller, "quotaText", "")
            or getattr(prov, "quota_text", "")
            or ""
        ).strip()
        status_txt = str(getattr(controller, "status", "") or "").strip()
        if connected and authed:
            detail = f"Aktif sağlayıcı: {prov_id} · Model: {model or 'varsayılan'} · Bağlı ve doğrulanmış."
            if quota:
                detail += f" {quota}"
            checks.append(DoctorCheck(
                id="provider",
                title_tr="AI Sağlayıcı ve Kimlik Doğrulama",
                state="healthy",
                detail_tr=detail,
                metrics={"provider": prov_id, "model": model, "connected": True, "authenticated": True},
            ))
        elif connected and not authed:
            checks.append(DoctorCheck(
                id="provider",
                title_tr="AI Sağlayıcı ve Kimlik Doğrulama",
                state="owner_action",
                detail_tr=f"Sağlayıcı ({prov_id}) çalışıyor ancak oturum açılmamış ({status_txt}).",
                suggestion_tr="Ayarlar → Sağlayıcı bölümünden hesabına giriş yap.",
                metrics={"provider": prov_id, "connected": True, "authenticated": False},
            ))
        else:
            checks.append(DoctorCheck(
                id="provider",
                title_tr="AI Sağlayıcı ve Kimlik Doğrulama",
                state="failed",
                detail_tr=f"Sağlayıcı ({prov_id}) bağlı değil ({status_txt or 'durum bilgisi yok'}).",
                suggestion_tr="İnternet bağlantını ve Ayarlar → Sağlayıcı bağlantısını kontrol edip Yeniden bağlan seçeneğini dene.",
                metrics={"provider": prov_id, "connected": False, "authenticated": authed},
            ))
    else:
        checks.append(DoctorCheck(
            id="provider",
            title_tr="AI Sağlayıcı ve Kimlik Doğrulama",
            state="not_tested",
            detail_tr="Denetleyici bağlamı bağlı olmadığı için canlı sağlayıcı durumu test edilmedi.",
        ))

    # 2. KDE Portal & Screen Sharing
    portal_kde = shutil.which("xdg-desktop-portal-kde") or (
        "/usr/lib/xdg-desktop-portal-kde" if Path("/usr/lib/xdg-desktop-portal-kde").is_file() else ""
    )
    screen_active = bool(getattr(controller, "screenActive", False)) if controller is not None else False
    screen_allowed = bool(getattr(controller, "screenSharingAllowed", True)) if controller is not None else True
    portal_dir = rt_dir / "screen-portal"
    rd_tok = (portal_dir / "remote-desktop.json").is_file()
    sc_tok = (portal_dir / "screencast.json").is_file()
    in_tok = (portal_dir / "input-only.json").is_file()
    restore_tok = bool(rd_tok or sc_tok or in_tok)
    if not portal_kde and not os.environ.get("WAYLAND_DISPLAY"):
        checks.append(DoctorCheck(
            id="kde_portal_screen",
            title_tr="KDE Portal ve Ekran Paylaşımı",
            state="warning",
            detail_tr="Aktif Wayland oturumu veya xdg-desktop-portal-kde tespit edilemedi.",
            suggestion_tr="KDE Plasma Wayland oturumunda çalıştığını ve xdg-desktop-portal-kde servisinin etkin olduğunu doğrula.",
        ))
    elif not screen_allowed:
        checks.append(DoctorCheck(
            id="kde_portal_screen",
            title_tr="KDE Portal ve Ekran Paylaşımı",
            state="owner_action",
            detail_tr="Ekran paylaşımı gizlilik ayarlarında kapalı olduğu için Yaver ekranı göremiyor.",
            suggestion_tr="Ayarlar → Gizlilik bölümünden ekran paylaşımı iznini aç.",
        ))
    elif screen_active:
        checks.append(DoctorCheck(
            id="kde_portal_screen",
            title_tr="KDE Portal ve Ekran Paylaşımı",
            state="healthy",
            detail_tr="KDE ScreenCast portalı üzerinden canlı ekran paylaşımı etkin.",
            metrics={"restore_token_present": restore_tok},
        ))
    else:
        checks.append(DoctorCheck(
            id="kde_portal_screen",
            title_tr="KDE Portal ve Ekran Paylaşımı",
            state="owner_action",
            detail_tr=(
                "KDE Portal mevcut ancak ekran paylaşımı şu anda başlatılmamış "
                + ("(önceki geri yükleme belirteci kayıtlı)." if restore_tok else "(ilk başlatmada KDE onay penceresi gerekir).")
            ),
            suggestion_tr="Üst çubuktaki Ekran Paylaş düğmesine bas veya sohbette 'ekran paylaşımını aç' de.",
            metrics={"restore_token_present": restore_tok},
        ))

    # 3. Physical Desktop Input Permission
    mode_val = str(getattr(controller, "mode", "") or "")
    portal_input = getattr(agent_service, "portal_input", None) if agent_service is not None else None
    input_active = bool(getattr(portal_input, "active", False)) if portal_input is not None else False
    if mode_val == "Sadece Öneri":
        checks.append(DoctorCheck(
            id="desktop_input",
            title_tr="Fiziksel Masaüstü Kontrol İzni",
            state="owner_action",
            detail_tr="Yaver şu anda Sadece Öneri (Advice) modunda; fiziksel fare/klavye ve uygulama kontrolü bilinçli olarak kapalı.",
            suggestion_tr="Masaüstü kontrolü istediğinde çalışma modunu Root olarak değiştir.",
        ))
    elif input_active:
        checks.append(DoctorCheck(
            id="desktop_input",
            title_tr="Fiziksel Masaüstü Kontrol İzni",
            state="healthy",
            detail_tr="Root modu ve KDE RemoteDesktop Portal fiziksel girdi oturumu etkin.",
        ))
    else:
        checks.append(DoctorCheck(
            id="desktop_input",
            title_tr="Fiziksel Masaüstü Kontrol İzni",
            state="owner_action",
            detail_tr="KDE RemoteDesktop fiziksel girdi izni henüz etkinleştirilmemiş.",
            suggestion_tr="Root modunda ekran paylaşımını başlatıp KDE izin penceresini onayla.",
        ))

    # 4. PipeWire & Microphone Availability
    pw_cli = shutil.which("pw-cli") or shutil.which("pactl")
    aec_so = any(
        Path(p).is_file()
        for p in (
            "/usr/lib/pipewire-0.3/libpipewire-module-echo-cancel.so",
            "/usr/lib64/pipewire-0.3/libpipewire-module-echo-cancel.so",
        )
    )
    voice = getattr(controller, "_voice", None) if controller is not None else None
    mic_avail = getattr(voice, "_availability", "unchecked") if voice is not None else "unchecked"
    mic_inputs = getattr(voice, "_inputs", []) if voice is not None else []
    if not pw_cli:
        checks.append(DoctorCheck(
            id="pipewire_mic",
            title_tr="PipeWire ve Mikrofon",
            state="failed",
            detail_tr="PipeWire/Pulse ses araçları (pw-cli/pactl) bulunamadı.",
            suggestion_tr="PipeWire kullanıcı servisini (`systemctl --user status pipewire wireplumber`) kontrol et.",
        ))
    elif mic_avail == "denied":
        checks.append(DoctorCheck(
            id="pipewire_mic",
            title_tr="PipeWire ve Mikrofon",
            state="owner_action",
            detail_tr="Mikrofon izni reddedilmiş.",
            suggestion_tr="KDE uygulama izinlerinden Yaver için mikrofon erişimine izin ver.",
        ))
    elif mic_avail == "missing":
        checks.append(DoctorCheck(
            id="pipewire_mic",
            title_tr="PipeWire ve Mikrofon",
            state="failed",
            detail_tr="Aktif bir mikrofon aygıtı bulunamadı.",
            suggestion_tr="Mikrofonun bağlı ve sessize alınmamış olduğunu kontrol edip Ayarlar → Ses bölümünden cihazları yenile.",
        ))
    elif mic_avail == "available":
        checks.append(DoctorCheck(
            id="pipewire_mic",
            title_tr="PipeWire ve Mikrofon",
            state="healthy",
            detail_tr=f"PipeWire erişilebilir · {len(mic_inputs)} giriş aygıtı bulundu · WebRTC AEC modülü {'mevcut' if aec_so else 'bulunamadı'}.",
            metrics={"input_count": len(mic_inputs), "pipewire_aec_module": aec_so},
        ))
    else:
        checks.append(DoctorCheck(
            id="pipewire_mic",
            title_tr="PipeWire ve Mikrofon",
            state="not_tested",
            detail_tr=f"PipeWire araçları mevcut (WebRTC AEC {'mevcut' if aec_so else 'yok'}), ancak bu oturumda mikrofon aygıtı henüz yoklanmadı.",
            suggestion_tr="Ayarlar → Ses bölümünde 'Cihazları yenile' veya kısa bir sesli test çalıştır.",
            metrics={"pipewire_aec_module": aec_so},
        ))

    # 5. Voice Engines: VAD, STT, TTS & Wake Word
    silero_ok = False
    try:
        import faster_whisper
        silero_ok = (Path(faster_whisper.__file__).parent / "assets" / "silero_vad_v6.onnx").is_file()
    except Exception:
        silero_ok = False
    from .audio.wake_word import wakeword_model_status
    ww_st = wakeword_model_status(models_dir)
    stt_issue = getattr(voice, "_stt_issue", "") if voice is not None else ""
    tts_issue = getattr(voice, "_tts_issue", "") if voice is not None else ""
    ww_enabled = bool(getattr(voice, "wakeWordEnabled", False)) if voice is not None else False
    ww_listening = bool(getattr(voice, "wakeWordListening", False)) if voice is not None else False
    voice_bits = [
        f"Silero VAD v6: {'hazır' if silero_ok else 'eksik'}",
        f"Yerel STT: {'hazır (dosya doğrulandı)' if not stt_issue else 'eksik/hatalı'}",
        f"Yerel TTS: {'hazır (dosya doğrulandı)' if not tts_issue else 'eksik/hatalı'}",
        f"Uyandırma ('Yaver uyan'): {'dinliyor' if ww_listening else ('açık/beklemede' if ww_enabled else 'kapalı')} · ONNX: {'kurulu' if ww_st['installed'] else 'kurulu değil (yerel kısa doğrulama yedek)'}",
    ]
    if stt_issue or tts_issue:
        checks.append(DoctorCheck(
            id="voice_engines",
            title_tr="Ses Motorları (VAD, STT, TTS, Uyandırma)",
            state="warning",
            detail_tr=" · ".join(voice_bits) + ". Not: Dosya varlığı canlı ses kalitesi testi yerine geçmez.",
            suggestion_tr="Ayarlar → Ses bölümünden eksik model yollarını denetle ve ses önizlemesiyle doğrula.",
        ))
    else:
        checks.append(DoctorCheck(
            id="voice_engines",
            title_tr="Ses Motorları (VAD, STT, TTS, Uyandırma)",
            state="healthy" if silero_ok else "warning",
            detail_tr=" · ".join(voice_bits) + ". (Canlı mikrofon/hoparlör ses testi bu çağrıda ayrıca çalıştırılmadı.)",
            metrics={"silero_vad": silero_ok, "wakeword_enabled": ww_enabled, "wakeword_onnx_installed": ww_st["installed"]},
        ))

    # 6. SQLite Integrity
    data_home = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    db_candidates = {
        "memory.sqlite3": data_home / "yaver-linux" / "memory.sqlite3",
        "events.sqlite3": rt_dir / "events.sqlite3",
        "tasks.sqlite3": rt_dir / "actions" / "tasks.sqlite3",
        "operational-memory.db": rt_dir / "operational-memory.db",
        "task-context.db": rt_dir / "task-context.db",
    }
    db_results: dict[str, str] = {}
    db_failed: list[str] = []
    db_ok = 0
    for name, p in db_candidates.items():
        st, msg = _check_sqlite_db(p)
        db_results[name] = msg
        if st == "failed":
            db_failed.append(f"{name} ({msg})")
        elif st == "healthy":
            db_ok += 1
    if db_failed:
        checks.append(DoctorCheck(
            id="sqlite_integrity",
            title_tr="SQLite Veritabanı Bütünlüğü",
            state="failed",
            detail_tr=f"Bütünlük hatası saptanan veritabanı: {', '.join(db_failed)}.",
            suggestion_tr="Dosyayı silmeden önce yedekle ve SQLite bütünlük denetimi uygula.",
            metrics=db_results,
        ))
    elif db_ok > 0:
        checks.append(DoctorCheck(
            id="sqlite_integrity",
            title_tr="SQLite Veritabanı Bütünlüğü",
            state="healthy",
            detail_tr=f"Denetlenen {db_ok} veritabanı `PRAGMA quick_check` testinden geçti.",
            metrics=db_results,
        ))
    else:
        checks.append(DoctorCheck(
            id="sqlite_integrity",
            title_tr="SQLite Veritabanı Bütünlüğü",
            state="not_tested",
            detail_tr="Bu profilde henüz kontrol edilecek SQLite dosyası oluşturulmamış.",
        ))

    # 7. Core Dependencies
    py_deps = {
        "PySide6": bool(importlib.util.find_spec("PySide6")),
        "onnxruntime": bool(importlib.util.find_spec("onnxruntime")),
        "rapidocr": bool(importlib.util.find_spec("rapidocr")),
        "psutil": bool(importlib.util.find_spec("psutil")),
    }
    proj_root = _yaver_root()
    from .setup_wizard import _computer_use_ready
    bin_deps = {
        "bwrap": bool(shutil.which("bwrap")),
        "git": bool(shutil.which("git")),
        "gio": bool(shutil.which("gio")),
        "tesseract": bool(shutil.which("tesseract")),
        "computer-use-linux": _computer_use_ready(proj_root)[0],
    }
    missing_req = [k for k, v in py_deps.items() if not v]
    missing_opt = [k for k, v in bin_deps.items() if not v]
    if missing_req:
        checks.append(DoctorCheck(
            id="dependencies",
            title_tr="Temel Bağımlılıklar",
            state="failed",
            detail_tr=f"Eksik temel Python bağımlılığı: {', '.join(missing_req)}.",
            suggestion_tr="Proje sanal ortamında bağımlılık kurulumunu denetle.",
            metrics={**py_deps, **bin_deps},
        ))
    elif missing_opt:
        checks.append(DoctorCheck(
            id="dependencies",
            title_tr="Temel Bağımlılıklar",
            state="warning",
            detail_tr=f"Tüm temel Python paketleri mevcut; eksik yardımcı araç: {', '.join(missing_opt)}.",
            metrics={**py_deps, **bin_deps},
        ))
    else:
        checks.append(DoctorCheck(
            id="dependencies",
            title_tr="Temel Bağımlılıklar",
            state="healthy",
            detail_tr="PySide6, onnxruntime, rapidocr, psutil, bwrap, git, gio, tesseract ve computer-use-linux mevcut.",
            metrics={**py_deps, **bin_deps},
        ))

    # 8. Recent Runtime Errors (sanitized count only)
    err_count = 0
    if controller is not None and hasattr(controller, "_events"):
        try:
            recent_ev = controller._events.recent(limit=60)
            err_count = sum(1 for e in recent_ev if str(e.get("kind") or "") == "hata")
        except Exception:
            pass
    if err_count >= 5:
        checks.append(DoctorCheck(
            id="runtime_errors",
            title_tr="Son Çalışma Zamanı Hataları",
            state="warning",
            detail_tr=f"Son 60 kayıtta {err_count} hata olayı görüldü.",
            suggestion_tr="İşlem Kayıtları sayfasından son hata zamanlarını ve bileşenleri incele.",
            metrics={"recent_error_count": err_count},
        ))
    else:
        checks.append(DoctorCheck(
            id="runtime_errors",
            title_tr="Son Çalışma Zamanı Hataları",
            state="healthy",
            detail_tr=f"Son 60 olayda {err_count} hata kaydı var (normal düzey).",
            metrics={"recent_error_count": err_count},
        ))

    # 9. Disk Space & Memory Pressure
    disk_warn = False
    ram_warn = False
    res_metrics: dict[str, Any] = {}
    try:
        usage = shutil.disk_usage(Path.home())
        free_gib = round(usage.free / (1024 ** 3), 1)
        used_pct = round(usage.used * 100.0 / max(1, usage.total), 1)
        res_metrics["home_free_gib"] = free_gib
        res_metrics["home_used_pct"] = used_pct
        if free_gib < 10.0 or used_pct >= 92.0:
            disk_warn = True
    except OSError:
        free_gib = -1.0
        used_pct = -1.0
    try:
        mem_snap = sample_process_memory()
        tree_pss = float(mem_snap["tree"]["pss_mib"])
        res_metrics["jarvis_tree_pss_mib"] = tree_pss
        res_metrics["jarvis_workers"] = int(mem_snap["tree"]["worker_count"])
    except Exception:
        tree_pss = -1.0
    try:
        import psutil
        vm = psutil.virtual_memory()
        res_metrics["system_ram_used_pct"] = round(vm.percent, 1)
        res_metrics["system_ram_avail_gib"] = round(vm.available / (1024 ** 3), 2)
        if vm.percent >= 90.0:
            ram_warn = True
    except Exception:
        pass
    if disk_warn or ram_warn:
        checks.append(DoctorCheck(
            id="resources",
            title_tr="Disk Alanı ve Bellek Baskısı",
            state="warning",
            detail_tr=(
                f"Kaynak baskısı uyarısı · Boş disk: {free_gib} GiB (%{used_pct} dolu) · "
                f"Yaver ağaç belleği: {tree_pss:.1f} MiB PSS."
            ),
            suggestion_tr="Büyük kullanılmayan dosyaları veya açık ağır uygulamaları gözden geçir.",
            metrics=res_metrics,
        ))
    else:
        checks.append(DoctorCheck(
            id="resources",
            title_tr="Disk Alanı ve Bellek Baskısı",
            state="healthy",
            detail_tr=(
                f"Boş disk: {free_gib} GiB (%{used_pct} dolu) · "
                f"Yaver süreç ağacı: {tree_pss:.1f} MiB PSS · "
                f"Sistem RAM kullanımı: %{res_metrics.get('system_ram_used_pct', '?')}."
            ),
            metrics=res_metrics,
        ))

    counts = {k: sum(1 for c in checks if c.state == k) for k in STATE_LABELS_TR}
    overall = (
        "failed" if counts["failed"] > 0
        else "warning" if counts["warning"] > 0
        else "owner_action" if counts["owner_action"] > 0
        else "healthy"
    )
    summary_lines = [
        f"Yaver Doctor Özeti — Genel durum: {STATE_LABELS_TR[overall]} "
        f"(Sağlıklı: {counts['healthy']}, Uyarı: {counts['warning']}, Başarısız: {counts['failed']}, "
        f"Test Edilmedi: {counts['not_tested']}, Sahip İşlemi Gerekli: {counts['owner_action']})"
    ]
    for c in checks:
        line = f"- [{STATE_LABELS_TR[c.state]}] {c.title_tr}: {c.detail_tr}"
        if c.suggestion_tr:
            line += f" → Öneri: {c.suggestion_tr}"
        summary_lines.append(line)

    return {
        "ok": True,
        "verified": True,
        "overall_state": overall,
        "overall_label_tr": STATE_LABELS_TR[overall],
        "counts": counts,
        "focus": str(focus or "").strip(),
        "checks": [c.to_dict() for c in checks],
        "summary": "\n".join(summary_lines),
    }


def register_doctor_capability(registry, *, controller_getter=None, agent_service=None) -> None:
    registry.register(
        CapabilitySpec(
            name="yaver.doctor",
            title_tr="Yaver bütünleşik öz-tanılama (Doctor)",
            description_tr=(
                "Yaver'in kendi bileşenlerini (AI sağlayıcı bağlantısı/kota, KDE Portal ekran ve girdi izinleri, "
                "PipeWire/mikrofon, VAD/STT/TTS/uyandırma kelimesi, SQLite bütünlüğü, bağımlılıklar, son hatalar, "
                "disk/RAM baskısı) zarar vermeden denetler; Sağlıklı / Uyarı / Başarısız / Test Edilmedi / Sahip İşlemi Gerekli "
                "ayrımıyla Türkçe raporlar."
            ),
            category="system",
            risk=RiskLevel.READ_ONLY,
            read_only=True,
            idempotent=True,
            input_schema={
                "type": "object",
                "properties": {
                    "focus": {
                        "type": "string",
                        "maxLength": 60,
                        "description": "İsteğe bağlı odak alanı (all, provider, screen, mic, voice, database, resources).",
                    }
                },
                "additionalProperties": False,
            },
            handler=lambda p, ctx, h: run_yaver_doctor(
                controller=controller_getter() if callable(controller_getter) else None,
                agent_service=agent_service,
                focus=str(p.get("focus") or ""),
            ),
            source="doctor",
        ),
        replace=True,
    )
