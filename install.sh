#!/usr/bin/env bash
# Yaver Linux — standart kurulum ve masaüstü entegrasyonu (kur.sh üzerine kurulu, sudo kullanmaz).
#
#   ./install.sh                # tam kullanıcı kurulumu + KDE uygulama menüsü ve simgeler
#   ./install.sh --desktop-only # yalnız KDE .desktop başlatıcısını ve SVG/PNG simgeleri güncelle
#   ./install.sh --check        # sistem denetimi
set -euo pipefail

ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
if [[ "${1:-}" == "--desktop-only" ]]; then
  shift
  VENV="${YAVER_VENV:-$ROOT/.venv}"
  PY="$VENV/bin/python"
  [[ -x "$PY" ]] || PY="$(command -v python3)"
  exec "$PY" "$ROOT/tools/install_desktop_entry.py" "$@"
fi
exec "$ROOT/kur.sh" "$@"
