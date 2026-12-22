"""Install the reviewed Computer Use build once (pinned SHA-256, sandbox probe). An installed version is left alone."""
from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))


def main() -> int:
    from yaver_linux.component_updates import ComponentUpdates
    try:
        updates = ComponentUpdates(ROOT / ".runtime")
        if not updates.first_install_available():
            print("  · Masaüstü kontrol motoru zaten kurulu")
            return 0
        print(f"  · Masaüstü kontrol motoru kuruldu ve doğrulandı ({updates.install_first()})")
        return 0
    except Exception as exc:
        print(f"  · Masaüstü kontrol motoru kurulamadı: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
