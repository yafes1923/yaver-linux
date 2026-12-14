#!/usr/bin/env bash
# Yaver Linux — tek komutla güvenli kurulum (kullanıcı kapsamı; sudo çalıştırmaz).
#
#   ./kur.sh                     # önerilen: çekirdek + ses + web + OCR + Muhafız
#   ./kur.sh --minimal           # yalnız arayüz ve sohbet
#   ./kur.sh --check             # hiçbir şey kurmadan sistemi denetle
#
# Seçenekler:
#   --venv DIR              Sanal ortam yeri (varsayılan: <proje>/.venv). Var olan ortam korunur.
#   --extras LİSTE          voice,web,ocr,browser,guardian (virgülle) veya "all"
#   --minimal               Ek özellik kurma
#   --with-pocket           Pocket TTS'yi ~/.local/share/yaver-linux/pocket-tts altına kur (~1 GB)
#   --muhafiz-servisi       Yaver kapalıyken Muhafız korumasını (systemd kullanıcı birimi) etkinleştir
#   --no-desktop            KDE menü kaydını oluşturma
#   --no-models             Ses modelini indirme
#   --check                 Yalnız denetle
#
# Mevcut kullanıcı verisi (hafıza, konuşmalar, ayarlar, profil) hiçbir koşulda silinmez.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
VENV="$ROOT/.venv"
EXTRAS="voice,web,ocr,guardian"
WITH_POCKET=0; MUHAFIZ_SERVICE=0; DESKTOP=1; MODELS=1; CHECK_ONLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --venv) VENV="$(realpath -m -- "$2")"; shift 2 ;;
    --extras) EXTRAS="$2"; shift 2 ;;
    --minimal) EXTRAS=""; shift ;;
    --with-pocket) WITH_POCKET=1; shift ;;
    --muhafiz-servisi|--guardian-service) MUHAFIZ_SERVICE=1; shift ;;
    --no-desktop) DESKTOP=0; shift ;;
    --no-models) MODELS=0; shift ;;
    --check) CHECK_ONLY=1; shift ;;
    -h|--help) sed -n '2,20p' "$0"; exit 0 ;;
    *) echo "Bilinmeyen seçenek: $1 (--help)" >&2; exit 2 ;;
  esac
done
[[ "$EXTRAS" == "all" ]] && EXTRAS="voice,web,ocr,browser,guardian"

ok()   { printf '  \e[32m✓\e[0m %s\n' "$*"; }
warn() { printf '  \e[33m!\e[0m %s\n' "$*"; }
step() { printf '\n\e[1m%s\e[0m\n' "$*"; }
SUGGEST=()

step "1/6 Sistem denetimi"
if [[ $EUID -eq 0 ]]; then echo "Kurulumu root olarak çalıştırma; kullanıcı hesabınla çalıştır." >&2; exit 1; fi
PY="$(command -v python3 || true)"
if [[ -z "$PY" ]] || ! "$PY" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 12) else 1)'; then
  echo "Python 3.12 veya üstü gerekli. Öneri: sudo pacman -S python" >&2; exit 1
fi
ok "Python $("$PY" -c 'import platform; print(platform.python_version())')"
[[ "${XDG_SESSION_TYPE:-}" == "wayland" ]] && ok "Wayland oturumu" || warn "Wayland oturumu algılanmadı (KDE Plasma Wayland önerilir)"
[[ "${XDG_CURRENT_DESKTOP:-}" == *KDE* ]] && ok "KDE Plasma" || warn "KDE Plasma algılanmadı"
have_pkg() { command -v pacman >/dev/null && pacman -Qq "$1" >/dev/null 2>&1; }
for pair in "xdg-desktop-portal-kde:Ekran paylaşımı ve girdi izni" "at-spi2-core:Erişilebilirlik (masaüstü denetimi)" \
            "ffmpeg:Ses dönüştürme" "secret-tool:libsecret" "clamav:Muhafız ClamAV imza motoru" "bubblewrap:Kum havuzu yalıtımı"; do
  pkg="${pair%%:*}"; why="${pair#*:}"
  if [[ "$pkg" == "secret-tool" ]]; then
    command -v secret-tool >/dev/null && ok "secret-tool (API anahtarları KWallet'ta)" || { warn "secret-tool yok — API anahtarları kaydedilemez"; SUGGEST+=(libsecret); }
  elif have_pkg "$pkg"; then ok "$pkg"; else warn "$pkg kurulu değil — $why"; SUGGEST+=("$pkg"); fi
done
if [[ ${#SUGGEST[@]} -gt 0 ]]; then
  echo; echo "  İsteğe bağlı sistem paketleri (kendin çalıştır; Yaver sudo kullanmaz):"
  echo "    sudo pacman -S --needed ${SUGGEST[*]}"
fi
if [[ $CHECK_ONLY -eq 1 ]]; then
  [[ -x "$VENV/bin/python" ]] && ok "Sanal ortam: $VENV" || warn "Sanal ortam yok: $VENV"
  exit 0
fi

step "2/6 Sanal ortam"
if [[ -x "$VENV/bin/python" ]]; then
  ok "Var olan ortam kullanılıyor: $VENV"
elif command -v uv >/dev/null 2>&1; then
  uv venv --system-site-packages "$VENV" >/dev/null
  ok "uv ile oluşturuldu: $VENV"
else
  "$PY" -m venv --system-site-packages "$VENV"
  ok "Oluşturuldu: $VENV"
fi

step "3/6 Yaver Linux ve seçili özellikler"
SPEC="$ROOT"; [[ -n "$EXTRAS" ]] && SPEC="$ROOT[$EXTRAS]"
echo "  Özellikler: ${EXTRAS:-yalnız çekirdek}"
if command -v uv >/dev/null 2>&1; then
  uv pip install --quiet --python "$VENV/bin/python" -e "$SPEC"
else
  "$VENV/bin/python" -m pip install --quiet --upgrade pip
  "$VENV/bin/python" -m pip install --quiet -e "$SPEC"
fi
ok "Paketler kuruldu ve doğrulandı"

step "4/6 Yerel ses modeli ve 'Yaver uyan'"
if [[ $MODELS -eq 1 && ",$EXTRAS," == *",voice,"* ]]; then
  "$VENV/bin/python" "$ROOT/tools/fetch_voice_model.py" && ok "Türkçe Piper sesi hazır (.models/)" || warn "Ses modeli indirilemedi; sesli yanıt kapalı kalır"
else ok "Atlandı"; fi
if [[ $WITH_POCKET -eq 1 ]]; then
  POCKET_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/yaver-linux/pocket-tts"
  PY312="$(command -v python3.12 || true)"
  if [[ -z "$PY312" ]]; then warn "Pocket TTS için python3.12 gerekli; Piper kullanılacak"
  else
    [[ -x "$POCKET_DIR/.venv/bin/python" ]] || "$PY312" -m venv "$POCKET_DIR/.venv"
    "$POCKET_DIR/.venv/bin/python" -m pip install --quiet pocket-tts && ok "Pocket TTS: $POCKET_DIR" || warn "Pocket TTS kurulamadı; Piper kullanılacak"
  fi
fi

step "5/6 KDE masaüstü menü kaydı"
if [[ $DESKTOP -eq 1 ]]; then
  EXEC_ARGS=(); [[ "$VENV" != "$ROOT/.venv" ]] && EXEC_ARGS=(--exec-path "$VENV/bin/python")
  "$VENV/bin/python" "$ROOT/tools/install_desktop_entry.py" "${EXEC_ARGS[@]}" >/dev/null && ok "KDE menüsünde: Yaver Linux"
else ok "Atlandı"; fi

step "6/6 Muhafız kesintisiz koruma"
if [[ $MUHAFIZ_SERVICE -eq 1 ]]; then
  # Çift Muhafız çakışmasını önle: eski jarvis-guardian etkinse durdur (silme)
  if systemctl --user is-active --quiet jarvis-guardian.service 2>/dev/null; then
    systemctl --user disable --now jarvis-guardian.service 2>/dev/null || true
    warn "Eski jarvis-guardian.service çakışmayı önlemek için durduruldu (geri dönüş için korundu)."
  fi
  PYTHONPATH="$ROOT/src" "$VENV/bin/python" -c "from pathlib import Path; from yaver_linux.agent.guardian_daemon import install_daemon_service as i; print(i(Path('$ROOT/.runtime'))['status']['label_tr'])"
else
  ok "Muhafız kesintisiz koruma: ilk açılış sihirbazından veya Güvenlik → Koruma Ayarları'ndan açılabilir"
fi

# Eski Jarvis zamanlayıcısını devral: etkin otomasyon varsa yaver-zamanlayici kurulur,
# jarvis-scheduler durdurulur (dosyaları geri dönüş için korunur).
if [[ -d "$ROOT/.runtime/actions" ]]; then
  PYTHONPATH="$ROOT/src" "$VENV/bin/python" -c "from pathlib import Path; from yaver_linux.agent.automation import adopt_legacy_scheduler as a; r=a(Path('$ROOT/.runtime/actions')); print('Zamanlayıcı devri:', 'yapıldı (' + str(r['active_tasks']) + ' etkin görev)' if r['adopted'] else r['reason'])" || warn "Zamanlayıcı devri yapılamadı"
fi

echo
echo "Kurulum tamamlandı. Başlat:  YAVER_VENV=\"$VENV\" \"$ROOT/yaver\"   (veya KDE menüsünden Yaver Linux)"
echo "İlk açılışta Türkçe karşılama sihirbazı sağlayıcıları, sesi ('Yaver uyan'), Muhafız'ı ve izinleri adım adım sorar."
