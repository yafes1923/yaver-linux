#!/usr/bin/env bash
# Yaver Linux — temiz ve geri alınabilir kaldırma aracı.
#
# Kullanım:
#   ./kaldir.sh                      # servisleri ve KDE menü/simge kaydını kaldırır; kişisel verileri KORUR
#   ./kaldir.sh --verileri-cope-tasi # kişisel verileri de geri alınabilir biçimde KDE Çöp'e taşır
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
TRASH_DATA=0
for arg in "$@"; do
  case "$arg" in
    --verileri-cope-tasi) TRASH_DATA=1 ;;
    -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
    *) echo "Bilinmeyen seçenek: $arg (--help)" >&2; exit 2 ;;
  esac
done

echo "Yaver Linux kaldırılıyor..."

# 1. Kullanıcı systemd birimlerini durdur ve kaldır
for unit in yaver-muhafiz.service yaver-zamanlayici.timer yaver-zamanlayici.service; do
  if [[ "${YAVER_ISOLATED_TEST:-0}" != "1" ]]; then
    systemctl --user disable --now "$unit" 2>/dev/null || true
  fi
  rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user/$unit"
done
if [[ "${YAVER_ISOLATED_TEST:-0}" != "1" ]]; then
  systemctl --user daemon-reload 2>/dev/null || true
fi
echo "  ✓ Kullanıcı servisleri ve zamanlayıcıları kaldırıldı."

# 2. KDE menü, otomatik başlatma, kullanıcı bağlantısı ve tüm boyutlardaki simge kayıtlarını kaldır
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
rm -f "$DATA_HOME/applications/yaver-linux.desktop"
rm -f "$CONFIG_HOME/autostart/yaver-linux.desktop"
rm -f "$DATA_HOME/icons/hicolor/scalable/apps/yaver-linux.svg"
for sz in 16x16 24x24 32x32 48x48 128x128 256x256 512x512; do
  rm -f "$DATA_HOME/icons/hicolor/$sz/apps/yaver-linux.png"
done
[[ -L "$HOME/.local/bin/yaver" ]] && rm -f "$HOME/.local/bin/yaver"
if [[ "${YAVER_ISOLATED_TEST:-0}" != "1" ]]; then
  update-desktop-database "$DATA_HOME/applications" 2>/dev/null || true
  gtk-update-icon-cache -f -t "$DATA_HOME/icons/hicolor" 2>/dev/null || true
  kbuildsycoca6 --noincremental 2>/dev/null || true
fi
echo "  ✓ KDE uygulama menüsü ve simge kayıtları kaldırıldı."

# 3. Kişisel veriler (varsayılan olarak korunur)
DATA_DIR="$DATA_HOME/yaver-linux"
if [[ $TRASH_DATA -eq 1 ]]; then
  for d in "$DATA_DIR" "$ROOT/.runtime"; do
    if [[ -e "$d" ]]; then
      if [[ "${YAVER_ISOLATED_TEST:-0}" == "1" && "$d" == "$ROOT/.runtime" ]]; then
        continue
      fi
      if command -v gio >/dev/null 2>&1; then
        gio trash "$d"
        echo "  ✓ Çöp'e taşındı (geri alınabilir): $d"
      else
        echo "  ! gio bulunamadı; veri güvenlik için silinmedi: $d"
      fi
    fi
  done
else
  echo "  ✓ Kişisel veriler korundu ($DATA_DIR)."
fi

# 4. KWallet ve Polkit bilgilendirmesi (parola/sudo gerektirmez, kullanıcıya listeler)
echo
echo "Notlar:"
echo "  • KWallet içindeki 'yaver-linux' kimlik kayıtları güvenlik için otomatik silinmedi."
echo "  • Eğer ayrıcalıklı Polkit yardımcıları (/usr/lib/yaver-linux) kurulduysa kendi yetkinizle kaldırabilirsiniz."
echo "  • Eski Jarvis Linux verileri ve servisleri bu işlemden etkilenmedi."
echo "Kaldırma tamamlandı."
