"""`agy acp --login` opens the OAuth link itself through `xdg-open` from PATH (it ignores $BROWSER). Yaver opens
the validated link in one tab, and the live AGY test must never open the owner's browser (Dec 5/6: the full
regression opened real Google sign-in pages in Brave)."""
from __future__ import annotations

import os
from pathlib import Path
import subprocess
import tempfile
import unittest

from yaver_linux.providers.antigravity_acp import AntigravityAcpProvider


class LoginBrowserShimTests(unittest.TestCase):
    def test_login_env_puts_a_noop_xdg_open_first_on_path(self):
        with tempfile.TemporaryDirectory() as td:
            log = Path(td) / "real-xdg-open.log"
            real = Path(td) / "realbin"; real.mkdir()
            (real / "xdg-open").write_text(f"#!/bin/sh\necho called >> {log}\n"); (real / "xdg-open").chmod(0o755)
            old = os.environ.get("PATH", "")
            os.environ["PATH"] = f"{real}{os.pathsep}{old}"
            try:
                env = AntigravityAcpProvider._login_env(None, runtime_dir=Path(td) / "rt")
            finally:
                os.environ["PATH"] = old
            path = env.value("PATH", "")
            first = Path(path.split(os.pathsep)[0])
            self.assertTrue((first / "xdg-open").is_file())
            self.assertEqual(first.stat().st_mode & 0o077, 0)  # private to the owner
            for prog in ("xdg-open", "kde-open", "gio", "sensible-browser", "x-www-browser"):
                r = subprocess.run(["sh", "-c", f"{prog} https://accounts.google.com/o/oauth2/auth"],
                                   env={"PATH": path}, check=False)
                self.assertEqual(r.returncode, 0, prog)
            self.assertFalse(log.exists())

    def test_live_agy_test_is_opt_in(self):
        src = (Path(__file__).with_name("test_acp_account_switching.py")).read_text(encoding="utf-8")
        body = src.split("def test_real_installed_agy_cli_rejects_invalid_code_without_logging_out_owner", 1)[1][:900]
        self.assertIn("YAVER_LIVE_AGY_TESTS", body)


if __name__ == "__main__":
    unittest.main()
