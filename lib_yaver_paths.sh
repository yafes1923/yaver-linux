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

# --- Dağıtım ve masaüstü algılama (yalnız okur; /etc/os-release kaynak olarak çalıştırılmaz) ---
yaver_os_release_value() {
  local key="$1" file="${YAVER_OS_RELEASE_FILE:-/etc/os-release}" line=""
  [[ -r "$file" ]] || return 0
  line="$(grep -m1 -E "^${key}=" "$file" 2>/dev/null || true)"
  line="${line#*=}"; line="${line#\"}"; line="${line%\"}"; line="${line#\'}"; line="${line%\'}"
  printf '%s' "$line"
}

yaver_detect_platform() {
  YAVER_OS_ID="$(yaver_os_release_value ID)"
  YAVER_OS_LIKE="$(yaver_os_release_value ID_LIKE)"
  YAVER_OS_NAME="$(yaver_os_release_value PRETTY_NAME)"
  [[ -n "$YAVER_OS_NAME" ]] || YAVER_OS_NAME="${YAVER_OS_ID:-bilinmeyen dağıtım}"
  case " ${YAVER_OS_ID} ${YAVER_OS_LIKE} " in
    *" arch "*|*" cachyos "*|*" manjaro "*|*" endeavouros "*) YAVER_OS_FAMILY="arch" ;;
    *" debian "*|*" ubuntu "*|*" linuxmint "*|*" pop "*|*" zorin "*|*" neon "*) YAVER_OS_FAMILY="debian" ;;
    *" fedora "*|*" rhel "*) YAVER_OS_FAMILY="fedora" ;;
    *" suse "*|*" opensuse "*) YAVER_OS_FAMILY="suse" ;;
    *) YAVER_OS_FAMILY="other" ;;
  esac
  YAVER_SESSION="${XDG_SESSION_TYPE:-bilinmiyor}"
  YAVER_DESKTOP="${XDG_CURRENT_DESKTOP:-bilinmiyor}"
  YAVER_PLASMA_MAJOR="${KDE_SESSION_VERSION:-}"
  if [[ -z "$YAVER_PLASMA_MAJOR" && "$YAVER_DESKTOP" == *KDE* ]] && command -v plasmashell >/dev/null 2>&1; then
    YAVER_PLASMA_MAJOR="$(plasmashell --version 2>/dev/null | grep -oE '[0-9]+' | head -n1 || true)"
  fi
  YAVER_PLATFORM_VERIFIED=0
  if [[ ( "$YAVER_OS_ID" == "cachyos" || "$YAVER_OS_ID" == "arch" ) && "$YAVER_DESKTOP" == *KDE* \
        && "$YAVER_SESSION" == "wayland" && "$YAVER_PLASMA_MAJOR" == "6" ]]; then
    YAVER_PLATFORM_VERIFIED=1
  fi
}

# Dağıtıma göre sistem paketi kurulum önerisi (Yaver bunu çalıştırmaz; yalnız gösterir).
yaver_pkg_hint() {
  case "${YAVER_OS_FAMILY:-other}" in
    arch) printf 'sudo pacman -S --needed %s' "$*" ;;
    debian) printf 'sudo apt install %s' "$(sed -E 's/(^| )python( |$)/\1python3 python3-venv\2/' <<<"$*")" ;;
    fedora) printf 'sudo dnf install %s' "$*" ;;
    suse) printf 'sudo zypper install %s' "$*" ;;
    *) printf 'dağıtımınızın paket yöneticisiyle kurun: %s' "$*" ;;
  esac
}

# --- Kurulum adım durumu (kesintiye dayanıklı devam) ---
YAVER_PROGRESS_FILE="$YAVER_STATE_DIR/install-progress"

yaver_progress_get() {
  [[ -f "$YAVER_PROGRESS_FILE" ]] || return 0
  grep -m1 -E "^$1=" "$YAVER_PROGRESS_FILE" 2>/dev/null | cut -d= -f2- || true
}

yaver_progress_set() {
  local key="$1" value="$2" tmp
  mkdir -p "$YAVER_STATE_DIR"
  tmp="$(mktemp "$YAVER_STATE_DIR/.install-progress.XXXXXX")"
  if [[ -f "$YAVER_PROGRESS_FILE" ]]; then
    grep -v -E "^${key}=" "$YAVER_PROGRESS_FILE" > "$tmp" 2>/dev/null || true
  fi
  printf '%s=%s\n' "$key" "$value" >> "$tmp"
  mv -f "$tmp" "$YAVER_PROGRESS_FILE"
}

# --- Bu kuruluma ait Yaver süreçleri (Jarvis ve başka kullanıcıların süreçleri hariç) ---
# Bir süreç yalnız aynı kullanıcıya ve aynı HOME'a aitse ve komut satırı ya da PYTHONPATH/YAVER_HOME
# bu kurulumun köküne (kaynak deposu, sanal ortam veya wheel başlatıcısı) işaret ediyorsa seçilir.
yaver_own_pids() {
  local root="$1" venv="${2:-}" wheel_py="${3:-}" pid cmd envs home
  command -v pgrep >/dev/null 2>&1 || return 0
  while read -r pid; do
    [[ -n "$pid" && "$pid" != "$$" && "$pid" != "${BASHPID:-}" && "$pid" != "$PPID" ]] || continue
    [[ -r "/proc/$pid/cmdline" ]] || continue
    cmd="$(tr '\0' ' ' < "/proc/$pid/cmdline" 2>/dev/null || true)"
    [[ "$cmd" == *yaver_linux* && "$cmd" != *jarvis_linux* ]] || continue
    envs="$(tr '\0' '\n' < "/proc/$pid/environ" 2>/dev/null || true)"
    home="$(printf '%s\n' "$envs" | grep -m1 '^HOME=' | cut -d= -f2- || true)"
    [[ "$home" == "$HOME" ]] || continue
    if [[ "$cmd" == *"$root/"* ]] \
       || [[ -n "$venv" && "$cmd" == *"$venv/"* ]] \
       || printf '%s\n' "$envs" | grep -qxF "PYTHONPATH=$root/src" \
       || printf '%s\n' "$envs" | grep -qxF "YAVER_HOME=$root" \
       || [[ -n "$wheel_py" && "$(readlink -f "/proc/$pid/exe" 2>/dev/null || true)" == "$(readlink -f "$wheel_py" 2>/dev/null || echo -)" ]]; then
      printf '%s\n' "$pid"
    fi
  done < <(pgrep -u "$(id -u)" -f "[y]aver_linux" 2>/dev/null || true)
}
