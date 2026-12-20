# Yaver Linux — kur.sh ve kaldir.sh için ortak sabitler ve yardımcı işlevler.
# Doğrudan çalıştırılmaz; `source` ile dahil edilir.
# SPDX-License-Identifier: GPL-3.0-or-later

YAVER_DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
YAVER_CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
YAVER_STATE_HOME="${XDG_STATE_HOME:-$HOME/.local/state}"
YAVER_STATE_DIR="$YAVER_STATE_HOME/yaver-linux"
YAVER_SNAP_DIR="$YAVER_STATE_DIR/install-snapshots"
YAVER_DATA_DIR="$YAVER_DATA_HOME/yaver-linux"
YAVER_SYSTEMD_USER_DIR="$YAVER_CONFIG_HOME/systemd/user"
YAVER_LOCAL_BIN="$HOME/.local/bin"

YAVER_SYSTEMD_UNITS=(
  "yaver-muhafiz.service"
  "yaver-zamanlayici.timer"
  "yaver-zamanlayici.service"
)
YAVER_ICON_SIZES=(16x16 22x22 24x24 32x32 48x48 64x64 96x96 128x128 256x256 512x512 16x16@2 22x22@2 24x24@2 32x32@2 48x48@2 64x64@2 128x128@2 256x256@2)

ok()   { printf '  \e[32m✓\e[0m %s\n' "$*"; }
warn() { printf '  \e[33m!\e[0m %s\n' "$*"; }
info() { printf '  \e[36m·\e[0m %s\n' "$*"; }
step() { printf '\n\e[1m%s\e[0m\n' "$*"; }

yaver_refresh_desktop_caches() {
  if [[ "${YAVER_ISOLATED_TEST:-0}" == "1" ]]; then
    return 0
  fi
  rm -f "${XDG_CACHE_HOME:-$HOME/.cache}/icon-cache.kcache" 2>/dev/null || true
  command -v update-desktop-database >/dev/null 2>&1 && update-desktop-database "$YAVER_DATA_HOME/applications" 2>/dev/null || true
  command -v gtk-update-icon-cache >/dev/null 2>&1 && gtk-update-icon-cache -f -t "$YAVER_DATA_HOME/icons/hicolor" 2>/dev/null || true
  command -v kbuildsycoca6 >/dev/null 2>&1 && kbuildsycoca6 --noincremental 2>/dev/null || true
}

yaver_path_has_local_bin() {
  case ":${PATH:-}:" in
    *":$YAVER_LOCAL_BIN:"*) return 0 ;;
    *) return 1 ;;
  esac
}
