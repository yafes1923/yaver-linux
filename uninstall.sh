#!/usr/bin/env bash
# Yaver Linux — temiz kaldırma sarmalayıcısı (kaldir.sh; varsayılan olarak kişisel verileri korur).
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
exec "$ROOT/kaldir.sh" "$@"
