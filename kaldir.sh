#!/usr/bin/env bash
# Yaver Linux — sadeleştirilmiş, temiz ve geri alınabilir kaldırma aracı.
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Kullanım:
#   ./kaldir.sh                      # servisleri ve KDE menü/simge kaydını kaldırır; kişisel verileri KORUR
#   ./kaldir.sh --verileri-cope-tasi # kişisel verileri de geri alınabilir biçimde KDE Çöp'e taşır
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib_yaver_paths.sh
source "$ROOT/lib_yaver_paths.sh"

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
for unit in "${YAVER_SYSTEMD_UNITS[@]}"; do
  if [[ "${YAVER_ISOLATED_TEST:-0}" != "1" ]]; then
    systemctl --user disable --now "$unit" 2>/dev/null || true
  fi
  rm -f "$YAVER_SYSTEMD_USER_DIR/$unit"
done
rm -f "$YAVER_SYSTEMD_USER_DIR/yaver-component-discovery.enabled"
if [[ "${YAVER_ISOLATED_TEST:-0}" != "1" ]]; then
  systemctl --user daemon-reload 2>/dev/null || true
fi
ok "Kullanıcı servisleri ve zamanlayıcıları kaldırıldı."

# 2. KDE menü, otomatik başlatma, kullanıcı bağlantısı ve tüm boyutlardaki simge kayıtlarını kaldır
rm -f "$YAVER_DATA_HOME/applications/yaver-linux.desktop"
rm -f "$YAVER_CONFIG_HOME/autostart/yaver-linux.desktop"
rm -f "$YAVER_CONFIG_HOME/autostart"/yaver-linux-*.desktop
rm -f "$YAVER_DATA_HOME/icons/hicolor/scalable/apps/yaver-linux.svg"
for sz in "${YAVER_ICON_SIZES[@]}"; do
  rm -f "$YAVER_DATA_HOME/icons/hicolor/$sz/apps/yaver-linux.png"
done
[[ -L "$YAVER_LOCAL_BIN/yaver" ]] && rm -f "$YAVER_LOCAL_BIN/yaver"
yaver_refresh_desktop_caches
ok "KDE uygulama menüsü ve simge kayıtları kaldırıldı."

# 3. Kişisel veriler (varsayılan olarak korunur)
if [[ $TRASH_DATA -eq 1 ]]; then
  for d in "$YAVER_DATA_DIR" "$ROOT/.runtime"; do
    if [[ -e "$d" ]]; then
      if [[ "${YAVER_ISOLATED_TEST:-0}" == "1" && "$d" == "$ROOT/.runtime" ]]; then
        continue
      fi
      if command -v gio >/dev/null 2>&1; then
        gio trash "$d"
        ok "Çöp'e taşındı (geri alınabilir): $d"
      else
        warn "gio bulunamadı; veri güvenlik için silinmedi: $d"
      fi
    fi
  done
else
  ok "Kişisel veriler korundu ($YAVER_DATA_DIR ve $ROOT/.runtime)."
fi

# 4. KWallet ve Polkit bilgilendirmesi (parola/sudo gerektirmez, kullanıcıya listeler)
echo
echo "Notlar:"
echo "  • KWallet içindeki 'yaver-linux' kimlik kayıtları güvenlik için otomatik silinmedi."
echo "  • Eğer ayrıcalıklı Polkit yardımcıları (/usr/lib/yaver-linux) kurulduysa kendi yetkinizle kaldırabilirsiniz."
echo "  • Eski Jarvis Linux verileri ve servisleri bu işlemden etkilenmedi."
echo "Kaldırma tamamlandı."
