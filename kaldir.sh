#!/usr/bin/env bash
# Yaver Linux — sadeleştirilmiş, temiz ve geri alınabilir kaldırma aracı.
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Kullanım:
#   ./kaldir.sh                                # servisleri, süreçleri ve KDE menü/simge/D-Bus kaydını kaldırır; kişisel verileri KORUR
#   ./kaldir.sh --verileri-cope-tasi           # kişisel verileri de geri alınabilir biçimde KDE Çöp'e taşır ("EVET" onayı ister)
#   ./kaldir.sh --verileri-cope-tasi --onayla  # etkileşimsiz onay (yalnız bilerek kullanın)
# Hem kaynak deposu (./kur.sh) hem wheel kurulumu ($XDG_DATA_HOME/yaver-linux/yaver başlatıcısı) için çalışır.
# Ortak sistem paketlerine, KWallet kayıtlarına ve Jarvis Linux süreçlerine/verilerine dokunmaz.
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=lib_yaver_paths.sh
source "$ROOT/lib_yaver_paths.sh"

TRASH_DATA=0
CONFIRMED=0
for arg in "$@"; do
  case "$arg" in
    --verileri-cope-tasi) TRASH_DATA=1 ;;
    --onayla|--evet) CONFIRMED=1 ;;
    -h|--help) sed -n '2,10p' "$0"; exit 0 ;;
    *) echo "Bilinmeyen seçenek: $arg (--help)" >&2; exit 2 ;;
  esac
done

WHEEL_LAUNCHER="$YAVER_DATA_DIR/yaver"
WHEEL_PY=""
if [[ -f "$WHEEL_LAUNCHER" ]]; then
  # Wheel başlatıcısı: `exec '<python>' -m yaver_linux "$@"` satırından yorumlayıcıyı oku (çalıştırmadan).
  WHEEL_PY="$(sed -n "s/^exec '\{0,1\}\([^' ]*\)'\{0,1\} -m yaver_linux.*/\1/p" "$WHEEL_LAUNCHER" | head -n1 || true)"
fi

# Kişisel veri silme yalnız ayrı ve açık onayla; onay yoksa hiçbir şey değiştirilmeden çıkılır.
if [[ $TRASH_DATA -eq 1 && $CONFIRMED -eq 0 ]]; then
  echo "UYARI: Kişisel veriler (hafıza, konuşmalar, ayarlar) Çöp'e taşınacak:"
  echo "  - $YAVER_DATA_DIR"
  [[ "${YAVER_ISOLATED_TEST:-0}" == "1" ]] || echo "  - $ROOT/.runtime"
  if [[ -t 0 ]]; then
    read -r -p "Onaylamak için büyük harflerle EVET yazın: " answer
  else
    answer=""
  fi
  if [[ "$answer" != "EVET" ]]; then
    echo "Onay verilmedi; hiçbir şey değiştirilmedi. (Etkileşimsiz kullanım: --verileri-cope-tasi --onayla)" >&2
    exit 3
  fi
fi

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

# 2. Bu kuruluma ait arka plan süreçlerini sonlandır (Jarvis ve başka kurulumların süreçleri hariç)
mapfile -t PIDS < <(yaver_own_pids "$ROOT" "$ROOT/.venv" "$WHEEL_PY")
if [[ ${#PIDS[@]} -gt 0 ]]; then
  kill -TERM "${PIDS[@]}" 2>/dev/null || true
  for _ in 1 2 3 4 5 6 7 8 9 10; do
    alive=0
    for pid in "${PIDS[@]}"; do kill -0 "$pid" 2>/dev/null && alive=1; done
    [[ $alive -eq 0 ]] && break
    sleep 0.3
  done
  for pid in "${PIDS[@]}"; do kill -0 "$pid" 2>/dev/null && kill -KILL "$pid" 2>/dev/null || true; done
  ok "Yaver arka plan süreçleri sonlandırıldı (${#PIDS[@]} süreç)."
else
  ok "Çalışan Yaver süreci yok."
fi

# 3. KDE menü, otomatik başlatma, kullanıcı bağlantısı, D-Bus ve tüm boyutlardaki simge kayıtlarını kaldır
rm -f "$YAVER_DATA_HOME/applications/yaver-linux.desktop"
if [[ "${YAVER_ISOLATED_TEST:-0}" != "1" ]]; then
  MASAUSTU="$(xdg-user-dir DESKTOP 2>/dev/null || true)"
  if [[ -n "$MASAUSTU" ]]; then rm -f "$MASAUSTU/yaver-linux.desktop"; fi
  rm -f "$YAVER_DATA_HOME/yaver-linux/masaustu-kisayolu.eklendi"
fi
rm -f "$YAVER_CONFIG_HOME/autostart/yaver-linux.desktop"
rm -f "$YAVER_CONFIG_HOME/autostart"/yaver-linux-*.desktop
rm -f "$YAVER_DATA_HOME/icons/hicolor/scalable/apps/yaver-linux.svg"
for sz in "${YAVER_ICON_SIZES[@]}"; do
  rm -f "$YAVER_DATA_HOME/icons/hicolor/$sz/apps/yaver-linux.png"
done
# Eski/elle eklenmiş oturum D-Bus etkinleştirme kayıtları (Yaver bugün D-Bus .service kurmaz)
rm -f "$YAVER_DATA_HOME/dbus-1/services"/org.yaverlinux.*.service
if [[ -L "$YAVER_LOCAL_BIN/yaver" ]]; then
  link_target="$(readlink "$YAVER_LOCAL_BIN/yaver" || true)"
  if [[ "$link_target" == "$ROOT/yaver" || "$link_target" == "$WHEEL_LAUNCHER" || ! -e "$YAVER_LOCAL_BIN/yaver" ]]; then
    rm -f "$YAVER_LOCAL_BIN/yaver"
  else
    warn "$YAVER_LOCAL_BIN/yaver başka bir kuruluma işaret ediyor ($link_target); korundu."
  fi
fi
# Wheel başlatıcısı otomatik üretilir (kişisel veri değildir); veriler ($YAVER_DATA_DIR/.runtime) korunur.
if [[ -f "$WHEEL_LAUNCHER" ]] && grep -q "Yaver Linux başlatıcısı (wheel" "$WHEEL_LAUNCHER" 2>/dev/null; then
  rm -f "$WHEEL_LAUNCHER"
  ok "Wheel başlatıcısı kaldırıldı ($WHEEL_LAUNCHER)."
fi
rm -f "$YAVER_STATE_DIR/install-progress" "$YAVER_STATE_DIR/install-fingerprint"
yaver_refresh_desktop_caches
ok "KDE uygulama menüsü, simge ve D-Bus kayıtları kaldırıldı."

# 4. Kişisel veriler (varsayılan olarak korunur)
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

# 5. KWallet ve Polkit bilgilendirmesi (parola/sudo gerektirmez, kullanıcıya listeler)
echo
echo "Notlar:"
echo "  • KWallet içindeki 'yaver-linux' kimlik kayıtları güvenlik için otomatik silinmedi."
echo "  • Eğer ayrıcalıklı Polkit yardımcıları (/usr/lib/yaver-linux) kurulduysa kendi yetkinizle kaldırabilirsiniz."
echo "  • Python sanal ortamı ($ROOT/.venv) ve ortak sistem paketleri yerinde bırakıldı."
echo "  • Eski Jarvis Linux verileri ve servisleri bu işlemden etkilenmedi."
echo "Kaldırma tamamlandı."
