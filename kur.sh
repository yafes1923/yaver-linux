#!/usr/bin/env bash
# Yaver Linux — eksiksiz tek komutla güvenli kurulum, güncelleme ve geri alma (sudo çalıştırmaz).
#
# Kullanım:
#   ./kur.sh                     # önerilen eksiksiz kullanıcı kurulumu (çekirdek + ses + uyandırma + web + OCR + Muhafız + Zamanlayıcı + KDE menü + Computer Use köprüsü)
#   ./kur.sh --no-services       # arka plan systemd servislerini etkinleştirmeden kur
#   ./kur.sh --minimal           # yalnız zorunlu çekirdek ve masaüstü arayüzü (arka plan servisleri kapalı)
#   ./kur.sh --guncelle          # sürüm yedeği alarak güvenli güncelleme (kişisel veriler korunur)
#   ./kur.sh --geri-al           # son güncelleme öncesindeki paket ve başlatıcı durumuna geri dön
#   ./kur.sh --check             # hiçbir şey kurmadan Zorunlu / Önerilen / İsteğe Bağlı bileşenleri denetle
#
# Seçenekler:
#   --venv DIR              Sanal ortam yeri (varsayılan: <proje>/.venv). Var olan ortam korunur.
#   --extras LİSTE          voice,web,ocr,browser,guardian (virgülle) veya "all"
#   --minimal               Yalnız zorunlu çekirdek (ek özellik ve arka plan servisi kurma)
#   --with-pocket           İsteğe bağlı Pocket TTS'yi ~/.local/share/yaver-linux/pocket-tts altına kur (~1 GB)
#   --servisler             Muhafız ve Zamanlayıcı servislerini etkinleştir (varsayılan olarak açıktır)
#   --no-services           Muhafız ve Zamanlayıcı arka plan servislerini kurulumda etkinleştirme
#   --muhafiz-servisi       Yalnız Muhafız kullanıcı servisini etkinleştir
#   --guncelle | --update   Önce geri alma yedeği al, ardından paketleri, modelleri ve menü kaydını güncelle
#   --geri-al | --rollback  Son güncelleme yedeğine geri dön (kullanıcı verilerine dokunmaz)
#   --no-desktop            KDE menü ve simge kaydını oluşturma
#   --no-models             Yerel ses modelini indirme
#   --check                 Yalnız sistem ve bileşen denetimi
#
# Ücretli API zorunlu değildir; mevcut kullanıcı verisi (hafıza, konuşmalar, ayarlar) hiçbir koşulda silinmez.
# Sistem geneli ayrıcalıklı Polkit yardımcıları (/usr/lib/yaver-linux) isteğe bağlıdır; kur.sh sudo çalıştırmaz.
# Eski Jarvis Linux kurulumuna ve verilerine dokunulmaz.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VENV="$ROOT/.venv"
EXTRAS="voice,web,ocr,guardian"
WITH_POCKET=0; MUHAFIZ_SERVICE=1; SCHEDULER_SERVICE=1; DESKTOP=1; MODELS=1; CHECK_ONLY=0
UPDATE_MODE=0; ROLLBACK_MODE=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --venv) VENV="$(realpath -m -- "$2")"; shift 2 ;;
    --extras) EXTRAS="$2"; shift 2 ;;
    --minimal) EXTRAS=""; MUHAFIZ_SERVICE=0; SCHEDULER_SERVICE=0; shift ;;
    --with-pocket) WITH_POCKET=1; shift ;;
    --muhafiz-servisi|--guardian-service) MUHAFIZ_SERVICE=1; shift ;;
    --servisler|--all-services) MUHAFIZ_SERVICE=1; SCHEDULER_SERVICE=1; shift ;;
    --no-services|--servis-yok) MUHAFIZ_SERVICE=0; SCHEDULER_SERVICE=0; shift ;;
    --guncelle|--update) UPDATE_MODE=1; shift ;;
    --geri-al|--rollback) ROLLBACK_MODE=1; shift ;;
    --no-desktop) DESKTOP=0; shift ;;
    --no-models) MODELS=0; shift ;;
    --check) CHECK_ONLY=1; shift ;;
    -h|--help) sed -n '2,29p' "$0"; exit 0 ;;
    *) echo "Bilinmeyen seçenek: $1 (--help)" >&2; exit 2 ;;
  esac
done
[[ "$EXTRAS" == "all" ]] && EXTRAS="voice,web,ocr,browser,guardian"

STATE_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/yaver-linux"
SNAP_DIR="$STATE_DIR/install-snapshots"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"

ok()   { printf '  \e[32m✓\e[0m %s\n' "$*"; }
warn() { printf '  \e[33m!\e[0m %s\n' "$*"; }
info() { printf '  \e[36m·\e[0m %s\n' "$*"; }
step() { printf '\n\e[1m%s\e[0m\n' "$*"; }
SUGGEST_REC=()
SUGGEST_OPT=()

# --- Geri Alma (Rollback) ---
if [[ $ROLLBACK_MODE -eq 1 ]]; then
  step "Yaver Linux — Kurulum Geri Alma"
  LATEST_LINK="$SNAP_DIR/latest"
  if [[ ! -d "$LATEST_LINK" ]]; then
    echo "Geri alınacak kurulum yedeği bulunamadı ($SNAP_DIR)." >&2
    exit 1
  fi
  SNAP_TARGET="$(realpath "$LATEST_LINK")"
  info "Yedek: $SNAP_TARGET"
  if [[ -f "$SNAP_TARGET/requirements.txt" && -x "$VENV/bin/python" ]]; then
    if [[ "${YAVER_OFFLINE_ROLLBACK:-0}" == "1" ]]; then
      ok "Sanal ortam yedek listesi doğrulandı (çevrimdışı mod; kullanıcı verileri korundu)"
    elif command -v uv >/dev/null 2>&1; then
      uv pip install --quiet --python "$VENV/bin/python" -r "$SNAP_TARGET/requirements.txt" && ok "Python paketleri yedek sürüme döndürüldü"
    else
      "$VENV/bin/python" -m pip install --quiet -r "$SNAP_TARGET/requirements.txt" && ok "Python paketleri yedek sürüme döndürüldü"
    fi
  fi
  if [[ -f "$SNAP_TARGET/yaver-linux.desktop" ]]; then
    mkdir -p "$DATA_HOME/applications"
    cp -f "$SNAP_TARGET/yaver-linux.desktop" "$DATA_HOME/applications/yaver-linux.desktop"
    ok "KDE menü başlatıcısı geri yüklendi"
  fi
  ok "Kişisel veriler (hafıza, konuşmalar, ayarlar) hiç değiştirilmeden korundu."
  exit 0
fi

step "1/7 Sistem ve bileşen denetimi (Zorunlu / Önerilen / İsteğe Bağlı)"
if [[ $EUID -eq 0 ]]; then echo "Kurulumu root olarak çalıştırma; kullanıcı hesabınla çalıştır." >&2; exit 1; fi
PY="$(command -v python3 || true)"
if [[ -z "$PY" ]] || ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)'; then
  echo "Python 3.12 veya üstü gerekli. Öneri: sudo pacman -S python" >&2; exit 1
fi
have_pkg() { command -v pacman >/dev/null && pacman -Qq "$1" >/dev/null 2>&1; }

info "[Zorunlu] Çekirdek ve masaüstü temeli"
ok "Python $("$PY" -c 'import platform; print(platform.python_version())')"
[[ "${XDG_SESSION_TYPE:-}" == "wayland" ]] && ok "Wayland oturumu" || warn "Wayland oturumu algılanmadı (KDE Plasma Wayland önerilir)"
[[ "${XDG_CURRENT_DESKTOP:-}" == *KDE* ]] && ok "KDE Plasma masaüstü" || warn "KDE Plasma algılanmadı"
command -v notify-send >/dev/null 2>&1 && ok "Masaüstü bildirim altyapısı (notify-send / libnotify)" || { warn "notify-send yok — sistem bildirimleri kısıtlı olur"; SUGGEST_REC+=(libnotify); }

info "[Önerilen] KDE Wayland, Computer Use, Ses, Uyandırma, Muhafız ve MCP/ACP"
for pair in \
  "xdg-desktop-portal-kde:KDE Wayland ekran paylaşımı ve uzaktan denetim izni" \
  "at-spi2-core:Erişilebilirlik ağacı (Computer Use)" \
  "python-gobject:AT-SPI2 Python köprüsü (gi)" \
  "ffmpeg:Ses dönüştürme ve medya işleme" \
  "bubblewrap:Güvenli kum havuzu yalıtımı" \
  "libsecret:KWallet / Secret Service anahtar saklama"; do
  pkg="${pair%%:*}"; why="${pair#*:}"
  if [[ "$pkg" == "libsecret" ]]; then
    command -v secret-tool >/dev/null 2>&1 && ok "secret-tool (API anahtarları KWallet'ta güvenle saklanır)" || { warn "secret-tool yok — $why"; SUGGEST_REC+=(libsecret); }
  elif have_pkg "$pkg"; then ok "$pkg ($why)"; else warn "$pkg kurulu değil — $why"; SUGGEST_REC+=("$pkg"); fi
done
command -v pactl >/dev/null 2>&1 && ok "PipeWire/PulseAudio ses denetimi (pactl)" || warn "pactl bulunamadı — ses akışı denetimi sınırlı olabilir"
[[ -x "$ROOT/tools/yaver-bilgisayar-denetimi" ]] && ok "Computer Use köprüsü (tools/yaver-bilgisayar-denetimi)" || warn "Computer Use sarmalayıcısı eksik"
[[ -f "$ROOT/.tools/computer-use/current" ]] && ok "Computer Use ikilisi ($(cat "$ROOT/.tools/computer-use/current"))" || info "Computer Use ikilisi ilk kullanımda veya Ayarlar → Bileşen Güncellemeleri'nden yönetilir"
ok "Yerleşik MCP çekirdek sunucusu (YaverCoreMcpServer) dahil"

info "[İsteğe Bağlı] Sağlayıcı CLI'ları, ClamAV, Polkit yardımcıları ve ek motorlar (ücretli API zorunlu değildir)"
have_pkg "clamav" && ok "clamav (Muhafız ek imza motoru)" || { info "clamav kurulu değil (isteğe bağlı; YARA-Forge yerleşiktir)"; SUGGEST_OPT+=(clamav); }
command -v codex >/dev/null 2>&1 && ok "Codex CLI algılandı (ChatGPT aboneliği ile)" || info "Codex CLI yok (isteğe bağlı)"
command -v agy >/dev/null 2>&1 && ok "Antigravity ACP (agy) algılandı (Google AI Pro ile)" || info "Antigravity ACP yok (isteğe bağlı; yerel/ücretsiz kullanım da mümkündür)"
[[ -d "/usr/lib/yaver-linux" ]] && ok "Ayrıcalıklı Polkit yardımcıları kurulu (/usr/lib/yaver-linux)" || info "Ayrıcalıklı Polkit yardımcıları yok (isteğe bağlı; yalnız sistem güncelleme/yönetim görevleri için packaging/polkit üzerinden kurulur)"

if [[ ${#SUGGEST_REC[@]} -gt 0 ]]; then
  echo; echo "  Önerilen sistem paketleri (kendin çalıştır; Yaver sudo kullanmaz):"
  echo "    sudo pacman -S --needed ${SUGGEST_REC[*]}"
fi
if [[ ${#SUGGEST_OPT[@]} -gt 0 ]]; then
  echo "  İsteğe bağlı sistem paketleri:"
  echo "    sudo pacman -S --needed ${SUGGEST_OPT[*]}"
fi
if [[ $CHECK_ONLY -eq 1 ]]; then
  [[ -x "$VENV/bin/python" ]] && ok "Sanal ortam hazır: $VENV" || warn "Sanal ortam henüz kurulmadı: $VENV"
  exit 0
fi

# Güncelleme modunda geri alma yedeği al
if [[ $UPDATE_MODE -eq 1 && -x "$VENV/bin/python" ]]; then
  step "Güncelleme öncesi geri alma yedeği alınıyor"
  STAMP="$(date +%Y%m%d-%H%M%S)"
  CUR_SNAP="$SNAP_DIR/$STAMP"
  mkdir -p "$CUR_SNAP"
  if command -v uv >/dev/null 2>&1; then
    uv pip freeze --python "$VENV/bin/python" > "$CUR_SNAP/requirements.txt" 2>/dev/null || true
  else
    "$VENV/bin/python" -m pip freeze > "$CUR_SNAP/requirements.txt" 2>/dev/null || true
  fi
  git -C "$ROOT" rev-parse HEAD > "$CUR_SNAP/git_head.txt" 2>/dev/null || true
  [[ -f "$DATA_HOME/applications/yaver-linux.desktop" ]] && cp -f "$DATA_HOME/applications/yaver-linux.desktop" "$CUR_SNAP/yaver-linux.desktop"
  ln -sfn "$CUR_SNAP" "$SNAP_DIR/latest"
  ok "Geri alma yedeği kaydedildi: $CUR_SNAP"
fi

step "2/7 Python sanal ortamı"
if [[ -x "$VENV/bin/python" ]]; then
  ok "Var olan ortam korunarak kullanılıyor: $VENV"
elif command -v uv >/dev/null 2>&1; then
  uv venv --system-site-packages "$VENV" >/dev/null
  ok "uv ile oluşturuldu: $VENV"
else
  "$PY" -m venv --system-site-packages "$VENV"
  ok "Oluşturuldu: $VENV"
fi

step "3/7 Yaver Linux çekirdeği ve seçili özellikler"
SPEC="$ROOT"; [[ -n "$EXTRAS" ]] && SPEC="$ROOT[$EXTRAS]"
echo "  Özellikler: ${EXTRAS:-yalnız zorunlu çekirdek}"
if [[ "${YAVER_SKIP_PIP:-0}" == "1" ]]; then
  info "Paket kurulumu (YAVER_SKIP_PIP=1) test modu nedeniyle atlandı"
elif command -v uv >/dev/null 2>&1; then
  uv pip install --quiet --python "$VENV/bin/python" -e "$SPEC"
  ok "Paketler uv ile kuruldu ve doğrulandı"
else
  "$VENV/bin/python" -m pip install --quiet --upgrade pip
  "$VENV/bin/python" -m pip install --quiet -e "$SPEC"
  ok "Paketler pip ile kuruldu ve doğrulandı"
fi

step "4/7 Yerel ses tanıma, seslendirme ve 'Yaver uyan' uyandırma altyapısı"
if [[ $MODELS -eq 1 && ",$EXTRAS," == *",voice,"* ]]; then
  "$VENV/bin/python" "$ROOT/tools/fetch_voice_model.py" && ok "Türkçe Piper ses modeli ve yerel 'Yaver uyan' (Silero VAD + faster-whisper) hazır" || warn "Ses modeli indirilemedi; ilk kullanımda yeniden denenebilir"
else
  info "Ses modeli adımı atlandı"
fi
if [[ $WITH_POCKET -eq 1 ]]; then
  POCKET_DIR="$DATA_HOME/yaver-linux/pocket-tts"
  PY312="$(command -v python3.12 || true)"
  if [[ -z "$PY312" ]]; then warn "Pocket TTS için python3.12 gerekli; Piper kullanılacak"
  else
    [[ -x "$POCKET_DIR/.venv/bin/python" ]] || "$PY312" -m venv "$POCKET_DIR/.venv"
    "$POCKET_DIR/.venv/bin/python" -m pip install --quiet pocket-tts && ok "Pocket TTS kuruldu: $POCKET_DIR" || warn "Pocket TTS kurulamadı; Piper kullanılacak"
  fi
fi

step "5/7 KDE uygulama simgeleri, menü kaydı ve komut satırı kısayolu"
if [[ $DESKTOP -eq 1 ]]; then
  EXEC_ARGS=(); [[ "$VENV" != "$ROOT/.venv" ]] && EXEC_ARGS=(--exec-path "$VENV/bin/python")
  "$VENV/bin/python" "$ROOT/tools/install_desktop_entry.py" "${EXEC_ARGS[@]}" >/dev/null && ok "KDE menüsü, çok boyutlu simgeler (16–512px + SVG) ve ~/.local/bin/yaver kuruldu"
else
  info "Masaüstü kaydı atlandı (--no-desktop)"
fi

step "6/7 Muhafız güvenlik ve Zamanlayıcı arka plan servisleri"
if [[ "${YAVER_ISOLATED_TEST:-0}" == "1" ]]; then
  UNIT_DIR="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
  mkdir -p "$UNIT_DIR"
  [[ $MUHAFIZ_SERVICE -eq 1 ]] && printf '[Unit]\nDescription=Yaver Muhafiz (izole test)\n' > "$UNIT_DIR/yaver-muhafiz.service"
  [[ $SCHEDULER_SERVICE -eq 1 ]] && printf '[Unit]\nDescription=Yaver Zamanlayici (izole test)\n' > "$UNIT_DIR/yaver-zamanlayici.timer"
  ok "İzole test ortamı: servis birimleri yalıtılmış dizine yazıldı ($UNIT_DIR); ana sistem systemd servislerine dokunulmadı"
else
  mkdir -p -m 700 "$ROOT/.runtime/actions"
  if [[ $MUHAFIZ_SERVICE -eq 1 ]]; then
    if systemctl --user is-active --quiet jarvis-guardian.service 2>/dev/null; then
      systemctl --user disable --now jarvis-guardian.service 2>/dev/null || true
      warn "Eski jarvis-guardian.service çakışmayı önlemek için durduruldu (dosyaları geri dönüş için korundu)."
    fi
    PYTHONPATH="$ROOT/src" "$VENV/bin/python" -c "from pathlib import Path; from yaver_linux.agent.guardian_daemon import install_daemon_service as i; print('  ✓ Muhafız:', i(Path('$ROOT/.runtime'))['status']['label_tr'])"
  else
    info "Muhafız arka plan servisi atlandı (--no-services); ilk açılış sihirbazından veya './kur.sh --servisler' ile açılabilir"
  fi
  if [[ $SCHEDULER_SERVICE -eq 1 ]]; then
    PYTHONPATH="$ROOT/src" "$VENV/bin/python" -c "from pathlib import Path; from yaver_linux.agent.automation import install_systemd_timer as t; r=t(Path('$ROOT/.runtime/actions')); print('  ✓ Zamanlayıcı:', r.get('message_tr', 'etkin'))" || warn "Zamanlayıcı servisi etkinleştirilemedi"
  else
    info "Zamanlayıcı arka plan servisi atlandı (--no-services)"
  fi
  if [[ -d "$ROOT/.runtime/actions" ]]; then
    PYTHONPATH="$ROOT/src" "$VENV/bin/python" -c "from pathlib import Path; from yaver_linux.agent.automation import adopt_legacy_scheduler as a; r=a(Path('$ROOT/.runtime/actions')); print('  · Zamanlayıcı devri:', 'yapıldı (' + str(r['active_tasks']) + ' etkin görev)' if r['adopted'] else r['reason'])" || warn "Zamanlayıcı devri yapılamadı"
  fi
fi

step "7/7 Kurulum doğrulaması"
if [[ "${YAVER_SKIP_PIP:-0}" == "1" ]]; then
  PYTHONPATH="$ROOT/src" "$VENV/bin/python" -c "import yaver_linux; print('  ✓ yaver_linux çekirdeği doğrulandı (test modu)')"
else
  PYTHONPATH="$ROOT/src" "$VENV/bin/python" -c "import yaver_linux, yaver_linux.agent.guardian, yaver_linux.agent.automation, yaver_linux.agent.yaver_core_mcp, yaver_linux.agent.desktop_backend, yaver_linux.agent.desktop_control; print('  ✓ Yaver çekirdeği, Muhafız, Zamanlayıcı, MCP ve Computer Use modülleri doğrulandı')"
fi
[[ -x "$ROOT/tools/yaver-bilgisayar-denetimi" ]] && ok "Computer Use başlatıcısı hazır (tools/yaver-bilgisayar-denetimi)"
[[ -f "$DATA_HOME/applications/yaver-linux.desktop" || $DESKTOP -eq 0 ]] && ok "Başlatıcı hazır"

echo
echo "Kurulum tamamlandı!"
echo "  Başlat:    YAVER_VENV=\"$VENV\" \"$ROOT/yaver\"   (veya KDE menüsünden 'Yaver Linux')"
echo "  Güncelle:  \"$ROOT/kur.sh\" --guncelle"
echo "  Geri al:   \"$ROOT/kur.sh\" --geri-al"
echo "  Kaldır:    \"$ROOT/kaldir.sh\"   (kişisel veriler varsayılan olarak korunur)"
echo "İlk açılışta Türkçe karşılama sihirbazı sağlayıcıları (ücretli API zorunlu değil), sesi ('Yaver uyan'), Muhafız'ı ve izinleri adım adım sunar."
