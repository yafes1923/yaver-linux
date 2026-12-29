import os
import sys

from .paths import project_root

_root = project_root()
_returned = os.environ.pop("YAVER_KURTARMA", "")  # alt süreçlere geçmesin
if (_root / ".yaver-update-pending").is_file() and (_root / "yaver").is_file() and not _returned:
    # Yarım kalan güncelleme: kurtarmayı bilen başlatıcıdan geçilir (menü kısayolu bu dosyayı doğrudan çağırabilir).
    os.environ.update(YAVER_VENV=sys.prefix, YAVER_KURTARMA="1")  # ikinci kez dönülmez
    os.execv(str(_root / "yaver"), [str(_root / "yaver"), *sys.argv[1:]])

from .app import main  # noqa: E402

raise SystemExit(main())
