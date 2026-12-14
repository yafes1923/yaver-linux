"""General GitHub application install pipeline (2026-12-13 owner request): AppImage, GUI archive, source build.

Findings that drove these rules (live candidates LocalSend AppImage, Pixelorama archive, nudoku source):
- "Linux-64bit"/"Linux-32bit"/"ARM32" assets scored equally, so a 32-bit or ARM archive could be chosen.
- AppImages need FUSE 2 (absent on this CachyOS host) and are compressed, so GUI detection marked them as
  terminal programs; the package's own desktop entry and icon were ignored.
- There was no source build, update, signature or missing-library check at all.
"""
from __future__ import annotations

import io
import json
import os
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace as NS

from yaver_linux.agent import external_sources as ext
from yaver_linux.agent import source_build as sb


def _done(rc=0, out="", err=""):
    return NS(returncode=rc, stdout=out, stderr=err)


class AssetScoreTests(unittest.TestCase):
    def test_word_size_names(self):
        s = lambda n: ext.asset_score(n, "x86_64")
        self.assertGreater(s("Pixelorama-Linux-64bit.tar.gz"), 0)
        self.assertEqual(s("Pixelorama-Linux-32bit.tar.gz"), -1)
        self.assertEqual(s("Pixelorama-Linux-ARM32.tar.gz"), -1)
        self.assertEqual(s("Pixelorama-Linux-ARM64.tar.gz"), -1)
        self.assertEqual(s("tool-linux-x86.tar.gz"), -1)
        self.assertGreater(s("tool-linux-x86_64.tar.gz"), 0)
        self.assertGreater(s("LocalSend-1.19.1-linux-x86-64.AppImage"), 0)
        self.assertEqual(ext.asset_score("Pixelorama-Linux-64bit.tar.gz", "aarch64"), -1)


def _appimage_tree(dest: Path, *, terminal_key: str = "") -> Path:
    root = dest / ext._APPIMAGE_ROOT
    (root / "usr" / "bin").mkdir(parents=True)
    apprun = root / "AppRun"
    apprun.write_text("#!/bin/sh\nexec \"$APPDIR/usr/bin/demo_app\" \"$@\"\n")
    apprun.chmod(0o755)
    binary = root / "usr" / "bin" / "demo_app"
    binary.write_bytes(b"\x7fELF-not-real")
    binary.chmod(0o755)
    (root / "demo.desktop").write_text(
        "[Desktop Entry]\nType=Application\nName=Demo Paylaş\nComment=Dosya paylaş\nExec=demo_app %U\n"
        f"Icon=demo-icon\nCategories=Network;\n{terminal_key}"
        "[Desktop Action New]\nName=Yeni\nExec=demo_app --new\n", encoding="utf-8")
    (root / "demo-icon.png").write_bytes(b"\x89PNG....")
    (root / "libbundled.so.1").write_bytes(b"\x7fELF")
    (root / "libbundled.so.1").chmod(0o755)
    return root


class LauncherFromPackageEntryTests(unittest.TestCase):
    def test_appimage_entry_name_icon_fieldcodes_and_gui(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            dest = ext.install_root(home) / "Owner-Demo" / "1.0"
            root = _appimage_tree(dest)
            exes = ext._executables(dest, "Owner/Demo")
            self.assertEqual(Path(exes[0]), root / "AppRun")
            self.assertNotIn("libbundled.so.1", " ".join(exes))
            info = ext.ensure_launcher("Owner/Demo", dest, exes, home=home)
            text = Path(info["launcher"]).read_text(encoding="utf-8")
            self.assertIn("Name=Demo Paylaş", text)
            self.assertIn(f'Exec="{root / "AppRun"}" %U', text)
            self.assertIn("Terminal=false", text)
            self.assertIn(f"Icon={root / 'demo-icon.png'}", text)
            self.assertIn("Categories=Network;", text)
            self.assertNotIn("Yeni", text)  # only [Desktop Entry] keys are taken

    def test_packaged_terminal_true_is_respected(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            dest = ext.install_root(home) / "Owner-Demo" / "1.0"
            _appimage_tree(dest, terminal_key="Terminal=true\n")
            info = ext.ensure_launcher("Owner/Demo", dest, ext._executables(dest, "Owner/Demo"), home=home)
            self.assertTrue(info["launcher_terminal"])


class AppImageUnpackTests(unittest.TestCase):
    def test_unpack_runs_runtime_offline_and_drops_image(self):
        with tempfile.TemporaryDirectory() as td:
            staging = Path(td)
            image = staging / "Demo.AppImage"
            image.write_bytes(b"\x7fELF")
            calls = []

            def runner(argv, **kw):
                calls.append(argv)
                (staging / ext._APPIMAGE_ROOT).mkdir()
                (staging / ext._APPIMAGE_ROOT / "AppRun").write_text("#!/bin/sh\n")
                return _done()

            res = ext.unpack_appimage(staging, "Demo.AppImage", runner=runner)
            self.assertTrue(res["unpacked"])
            self.assertFalse(image.exists())
            argv = calls[0]
            self.assertIn("--unshare-all", argv)
            self.assertEqual(argv[-2:], [str(image), "--appimage-extract"])

    def test_failed_unpack_keeps_image(self):
        with tempfile.TemporaryDirectory() as td:
            staging = Path(td)
            (staging / "Demo.AppImage").write_bytes(b"\x7fELF")
            res = ext.unpack_appimage(staging, "Demo.AppImage", runner=lambda argv, **kw: _done(1))
            self.assertFalse(res["unpacked"])
            self.assertTrue((staging / "Demo.AppImage").exists())


class MissingLibraryTests(unittest.TestCase):
    def test_reports_only_libraries_neither_system_nor_package_provide(self):
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td)
            exe = dest / "app"
            exe.write_bytes(b"\x7fELF....")
            exe.chmod(0o755)
            (dest / "libbundled.so.1").write_bytes(b"x")

            def runner(argv, **kw):
                if argv[0] == "readelf":
                    return _done(out=" 0x1 (NEEDED) Shared library: [libc.so.6]\n"
                                     " 0x1 (NEEDED) Shared library: [libbundled.so.1]\n"
                                     " 0x1 (NEEDED) Shared library: [libfuse.so.2]\n")
                return _done(out="3 libs found\n\tlibc.so.6 (libc6,x86-64) => /usr/lib/libc.so.6\n")

            self.assertEqual(ext.missing_libraries(dest, [str(exe)], runner=runner), ["libfuse.so.2"])


def _release(assets):
    return {"repo": "Owner/Demo", "tag": "v2", "assets": assets}


class SignatureTests(unittest.TestCase):
    def test_no_signature(self):
        res = ext.verify_release_signature(_release([{"name": "a.tar.gz", "download_url": "u"}]), "a.tar.gz", b"x")
        self.assertEqual(res["status"], "none")

    def test_minisign_reported_unverified(self):
        rel = _release([{"name": "a.tar.gz", "download_url": "u"}, {"name": "a.tar.gz.minisig", "download_url": "s"}])
        self.assertEqual(ext.verify_release_signature(rel, "a.tar.gz", b"x")["status"], "unverified")

    def _gpg(self, status_line):
        rel = _release([{"name": "a.tar.gz", "download_url": "u"}, {"name": "a.tar.gz.asc", "download_url": "s"}])
        reads = []

        def read(url, limit):
            reads.append(url)
            return b"-----BEGIN PGP PUBLIC KEY BLOCK-----\n..." if url.endswith(".gpg") else b"sig"

        def runner(argv, **kw):
            return _done(out=status_line if "--verify" in argv else "")

        res = ext.verify_release_signature(rel, "a.tar.gz", b"data", read=read, runner=runner)
        self.assertIn("https://github.com/Owner.gpg", reads)
        return res

    def test_good_signature(self):
        self.assertEqual(self._gpg("[GNUPG:] GOODSIG ABC Owner\n")["status"], "good")

    def test_bad_signature_blocks(self):
        self.assertEqual(self._gpg("[GNUPG:] BADSIG ABC Owner\n")["status"], "bad")

    def test_unknown_key_is_unverified_not_good(self):
        self.assertEqual(self._gpg("[GNUPG:] ERRSIG ABC 1 8 00 0 9\n[GNUPG:] NO_PUBKEY ABC\n")["status"], "unverified")


def _tar_gz(files: dict[str, bytes], links: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            info.mode = 0o755 if name.endswith((".sh", "configure")) else 0o644
            tf.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tf.addfile(info)
    return buf.getvalue()


class SourceBuildTests(unittest.TestCase):
    def test_build_system_detection_and_plans(self):
        with tempfile.TemporaryDirectory() as td:
            src = Path(td)
            (src / "configure.ac").write_text("AC_INIT")
            (src / "Makefile.am").write_text("")
            system, tools = sb.detect_build_system(src)
            self.assertEqual(system, "autoreconf")
            plan = sb.build_plan(system, src, Path("/x/dest"), 4)
            self.assertEqual(plan[0][0], ["autoreconf", "-fi"])
            self.assertIn(["./configure", "--prefix=/x/dest"], [a for a, _ in plan])
            self.assertFalse(any(net for _, net in plan))
            (src / "Cargo.toml").write_text("[package]")
            self.assertEqual(sb.detect_build_system(src)[0], "cargo")
            cargo = sb.build_plan("cargo", src, Path("/x/dest"), 2)
            self.assertEqual([net for _, net in cargo], [True, False])
            self.assertIn("--offline", cargo[1][0])

    def test_missing_toolchain_is_reported_not_installed(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            src_archive = _tar_gz({"proj-1.0/CMakeLists.txt": b"project(x)"})
            read = lambda url, limit: (json.dumps({"tag_name": "1.0"}).encode() if "api.github.com" in url
                                       else src_archive)
            with self.assertRaises(sb.SourceBuildError) as ctx:
                sb.build_user_release_from_source("Owner/Proj", read=read, home=home,
                                                  which=lambda t: None if t == "cmake" else "/usr/bin/" + t,
                                                  runner=lambda *a, **k: self.fail("nothing may run"))
            self.assertIn("cmake", str(ctx.exception))
            self.assertFalse((ext.install_root(home) / "Owner-Proj" / "1.0").exists())
            # Kurulamayan proje için boş proje klasörü de kalmamalı (canlı testte ~/.local/opt altında kalıyordu).
            self.assertFalse((ext.install_root(home) / "Owner-Proj").exists())

    def test_sandboxed_build_installs_into_user_space(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            src_archive = _tar_gz({"proj-1.0/configure": b"#!/bin/sh\n", "proj-1.0/main.c": b"int main(){}"},
                                  links={"proj-1.0/README": "main.c"})
            read = lambda url, limit: (json.dumps({"tag_name": "1.0", "html_url": "h"}).encode()
                                       if "api.github.com" in url else src_archive)
            steps = []

            def runner(argv, **kw):
                inner = argv[argv.index("--") + 1:]
                steps.append((inner, "--unshare-net" in argv))
                if inner[:2] == ["make", "install"]:
                    dest = Path(argv[argv.index("--bind", argv.index("--bind") + 1) + 1])
                    (dest / "bin").mkdir(parents=True, exist_ok=True)
                    (dest / "bin" / "proj").write_bytes(b"\x7fELF")
                    (dest / "bin" / "proj").chmod(0o755)
                return _done()

            res = sb.build_user_release_from_source("Owner/Proj", read=read, home=home, runner=runner,
                                                    which=lambda t: "/usr/bin/" + t)
            dest = ext.install_root(home) / "Owner-Proj" / "1.0"
            self.assertTrue(res["ok"])
            self.assertEqual([s[0][0] for s in steps], ["./configure", "make", "make"])
            self.assertTrue(all(offline for _, offline in steps))
            manifest = json.loads((dest / ".yaver-release.json").read_text())
            self.assertEqual(manifest["method"], "source")
            self.assertEqual(len(manifest["source_sha256"]), 64)
            self.assertTrue((dest / ".jarvis-build.log").is_file())
            self.assertIn("kum havuzunda", res["summary"])

    def test_source_build_adopts_upstream_desktop_entry_for_file_launch(self):
        # Canlı test (nsxiv): make install .desktop dosyasını kurmuyordu; Yaver'in ürettiği başlatıcıda %F ve
        # MimeType yoktu, görsel açma isteği MIME eşleşmesi bulunamadığı için engelleniyordu.
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            src_archive = _tar_gz({
                "proj-1.0/Makefile": b"all:\n",
                "proj-1.0/etc/proj.desktop": ("[Desktop Entry]\nType=Application\nName=Proj Viewer\n"
                                              "Exec=proj %F\nIcon=proj\nMimeType=image/png;image/jpeg;\n").encode(),
                "proj-1.0/etc/proj.desktop.in": b"[Desktop Entry]\nName=@NAME@\nExec=@BIN@\n",
                "proj-1.0/etc/other.desktop": b"[Desktop Entry]\nType=Application\nName=Other\nExec=other\n",
                "proj-1.0/icon/proj.png": b"\x89PNG",
            })
            read = lambda url, limit: (json.dumps({"tag_name": "1.0", "html_url": "h"}).encode()
                                       if "api.github.com" in url else src_archive)

            def runner(argv, **kw):
                inner = argv[argv.index("--") + 1:]
                if inner[:2] == ["make", "install"]:
                    dest = Path(argv[argv.index("--bind", argv.index("--bind") + 1) + 1])
                    (dest / "bin").mkdir(parents=True, exist_ok=True)
                    (dest / "bin" / "proj").write_bytes(b"\x7fELF")
                    (dest / "bin" / "proj").chmod(0o755)
                return _done()

            res = sb.build_user_release_from_source("Owner/Proj", read=read, home=home, runner=runner,
                                                    which=lambda t: "/usr/bin/" + t)
            self.assertTrue(res["ok"])
            dest = ext.install_root(home) / "Owner-Proj" / "1.0"
            apps = sorted(p.name for p in (dest / "share" / "applications").glob("*"))
            self.assertEqual(apps, ["proj.desktop"])  # .in şablonu ve başka ikiliye ait kayıt alınmaz
            entry = ext.embedded_desktop_entry(dest)
            self.assertEqual(entry["Name"], "Proj Viewer")
            self.assertEqual(entry["Exec_codes"], "%F")
            self.assertIn("image/png", entry["MimeType"])
            self.assertTrue(ext._resolve_icon(dest, entry["Icon"]).endswith("proj.png"))

    def test_hidden_upstream_entry_still_supplies_file_codes_and_mime(self):
        # nsxiv'in resmî kaydı NoDisplay=true taşır (dosyasız açılmaz); %F ve MimeType yine de kullanılmalı.
        with tempfile.TemporaryDirectory() as td:
            dest = Path(td)
            apps = dest / "share" / "applications"
            apps.mkdir(parents=True)
            (apps / "viewer.desktop").write_text("[Desktop Entry]\nType=Application\nName=Viewer\nExec=viewer %F\n"
                                                 "MimeType=image/png;\nNoDisplay=true\nIcon=viewer\n", encoding="utf-8")
            entry = ext.embedded_desktop_entry(dest)
            self.assertEqual(entry.get("Exec_codes"), "%F")
            self.assertIn("image/png", entry.get("MimeType", ""))
            (apps / "a-shown.desktop").write_text("[Desktop Entry]\nType=Application\nName=Shown\nExec=shown\n",
                                                  encoding="utf-8")
            self.assertEqual(ext.embedded_desktop_entry(dest)["Name"], "Shown")  # görünen kayıt önceliklidir

    def test_escaping_link_in_source_is_refused(self):
        with tempfile.TemporaryDirectory() as td:
            arch = Path(td) / "s.tar.gz"
            arch.write_bytes(_tar_gz({"p/a.c": b"x"}, links={"p/evil": "../../etc/passwd"}))
            out = Path(td) / "out"
            out.mkdir()
            with self.assertRaises(sb.SourceBuildError):
                sb.extract_source(arch, out)


class UpdateTests(unittest.TestCase):
    def test_update_uses_same_method_and_trashes_old(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            old = ext.install_root(home) / "Owner-Demo" / "1.0"
            old.mkdir(parents=True)
            (old / ".yaver-release.json").write_text(json.dumps(
                {"repo": "Owner/Demo", "tag": "1.0", "asset": "Demo-1.0-linux-x86_64.AppImage", "method": "release"}))
            rel = {"repo": "Owner/Demo", "tag": "1.1", "recommended_asset": "Demo-cli-1.1-linux-x86_64.tar.gz",
                   "assets": [{"name": "Demo-1.1-linux-x86_64.AppImage", "linux_score": 80},
                              {"name": "Demo-cli-1.1-linux-x86_64.tar.gz", "linux_score": 80}]}
            installed = {}
            trashed = []
            orig_latest, orig_install = ext.github_latest_release, ext.install_user_release
            ext.github_latest_release = lambda repo, read=None: rel

            def fake_install(repo, asset, **kw):
                installed["asset"] = asset
                new = ext.install_root(home) / "Owner-Demo" / "1.1"
                new.mkdir(parents=True)
                return {"ok": True, "path": str(new), "summary": "kuruldu"}

            ext.install_user_release = fake_install
            try:
                res = ext.update_user_release("Owner/Demo", home=home, trash=lambda p: trashed.append(p))
                check = None
            finally:
                ext.github_latest_release, ext.install_user_release = orig_latest, orig_install
            self.assertEqual(installed["asset"], "Demo-1.1-linux-x86_64.AppImage")  # same artifact kind
            self.assertEqual(trashed, [old])
            self.assertEqual((res["updated_from"], res["updated_to"]), ("1.0", "1.1"))

    def test_up_to_date_changes_nothing(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            cur = ext.install_root(home) / "Owner-Demo" / "1.1"
            cur.mkdir(parents=True)
            (cur / ".yaver-release.json").write_text(json.dumps({"repo": "Owner/Demo", "tag": "1.1"}))
            orig = ext.github_latest_release
            ext.github_latest_release = lambda repo, read=None: {"tag": "1.1", "assets": []}
            try:
                res = ext.update_user_release("Owner/Demo", home=home, trash=lambda p: self.fail("no trash"))
            finally:
                ext.github_latest_release = orig
            self.assertTrue(res["up_to_date"])


if __name__ == "__main__":
    unittest.main()


class GraphicalDetectionTests(unittest.TestCase):
    """Pixelorama (Godot, 73 MB) was marked a terminal program: its X11/Wayland names sit past the old 48 MB scan."""

    def test_marker_deep_in_large_binary_and_across_chunk_edge(self):
        with tempfile.TemporaryDirectory() as td:
            exe = Path(td) / "engine.x86_64"
            with exe.open("wb") as fh:
                fh.write(b"\x7fELF")
                fh.seek(8 * 1024 * 1024 - 5)  # marker straddles the first chunk boundary
                fh.write(b"wl_display_connect\x00")
                fh.seek(60 * 1024 * 1024)
                fh.write(b"\x00")
            self.assertTrue(ext._looks_graphical(exe))
            plain = Path(td) / "cli"
            plain.write_bytes(b"\x7fELF" + b"\x00" * 1024 + b"libc.so.6")
            self.assertFalse(ext._looks_graphical(plain))


class LauncherRepairTests(unittest.TestCase):
    """Live Pixelorama retry: fixing a wrongly typed launcher needed a full install approval in Root mode."""

    def test_repair_rebuilds_launcher_without_download(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            dest = ext.install_root(home) / "Owner-Demo" / "1.0"
            _appimage_tree(dest)
            (dest / ".yaver-release.json").write_text(json.dumps({"repo": "Owner/Demo", "tag": "1.0"}))
            launcher = ext._launcher_path("Owner/Demo", home)
            launcher.parent.mkdir(parents=True)
            launcher.write_text("[Desktop Entry]\nType=Application\nName=Demo\nExec=/x\nTerminal=true\n")
            res = ext.repair_user_release_launcher("Owner/Demo", home=home)
            self.assertTrue(res["repaired"])
            self.assertFalse(res["downloaded"])
            self.assertIn("Terminal=false", launcher.read_text(encoding="utf-8"))

    def test_repair_refuses_unknown_repo(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ext.ExternalSourceError):
                ext.repair_user_release_launcher("Owner/Nothing", home=Path(td))

    def test_capability_needs_no_root_approval(self):
        from unittest.mock import MagicMock
        from yaver_linux.agent.app_install import AppInstallService
        from yaver_linux.agent.registry import CapabilityRegistry
        reg = CapabilityRegistry()
        AppInstallService(package_service=MagicMock(), gui_invoke=MagicMock()).register_capabilities(reg)
        spec = reg.get("packages.repair_user_release_launcher")
        self.assertFalse(spec.requires_approval_in_root)
        self.assertEqual(spec.risk.name, "LOW")


class SourceBuildFeatureTests(unittest.TestCase):
    """nudoku printed 'compiled without cairo support, compile with --enable-cairo' and Yaver had no way to do so."""

    def test_feature_validation(self):
        self.assertEqual(sb.normalize_features("autoreconf", ["--enable-cairo", "--enable-cairo"]), ["--enable-cairo"])
        self.assertEqual(sb.normalize_features("meson", ["-Dgui=true"]), ["-Dgui=true"])
        for system, bad in (("autotools", "--prefix=/usr"), ("autotools", "--enable-x;rm"), ("autotools", "CC=evil"),
                            ("cmake", "-DCMAKE_C_COMPILER=x"), ("meson", "-Dprefix=/usr"), ("cargo", "--features")):
            with self.assertRaises(sb.SourceBuildError, msg=bad):
                sb.normalize_features(system, [bad])
        plan = sb.build_plan("autoreconf", Path("/s"), Path("/d"), 2, ["--enable-cairo"])
        self.assertIn(["./configure", "--prefix=/d", "--enable-cairo"], [a for a, _ in plan])

    def _build(self, home, features, fail_configure=False):
        src_archive = _tar_gz({"proj-1.0/configure": b"#!/bin/sh\n"})
        read = lambda url, limit: (json.dumps({"tag_name": "1.0"}).encode() if "api.github.com" in url else src_archive)
        seen = []

        def runner(argv, **kw):
            inner = argv[argv.index("--") + 1:]
            seen.append(inner)
            if inner[0] == "./configure" and fail_configure:
                return _done(1, err="configure: error: cairo not found")
            if inner[:2] == ["make", "install"]:
                dest = Path(argv[argv.index("--bind", argv.index("--bind") + 1) + 1])
                (dest / "bin").mkdir(parents=True, exist_ok=True)
                (dest / "bin" / "proj").write_bytes(b"\x7fELF")
                (dest / "bin" / "proj").chmod(0o755)
            return _done()

        trashed = []
        orig = ext._move_to_trash
        ext._move_to_trash = lambda p: trashed.append(Path(p)) or __import__("shutil").rmtree(p)
        try:
            res = sb.build_user_release_from_source("Owner/Proj", read=read, home=home, runner=runner,
                                                    which=lambda t: "/usr/bin/" + t, features=features)
        finally:
            ext._move_to_trash = orig
        return res, seen, trashed

    def test_rebuild_same_version_with_feature_and_restore_on_failure(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            dest = ext.install_root(home) / "Owner-Proj" / "1.0"
            self._build(home, [])
            res, seen, _ = self._build(home, [])
            self.assertTrue(res["already_installed"])  # same switches: nothing rebuilt
            with self.assertRaises(sb.SourceBuildError):
                self._build(home, ["--enable-cairo"], fail_configure=True)
            self.assertEqual(json.loads((dest / ".yaver-release.json").read_text())["features"], [])  # old restored
            res, seen, trashed = self._build(home, ["--enable-cairo"])
            self.assertTrue(res["rebuilt"])
            self.assertIn(["./configure", f"--prefix={dest}", "--enable-cairo"], seen)
            self.assertEqual(json.loads((dest / ".yaver-release.json").read_text())["features"], ["--enable-cairo"])
            self.assertTrue(any(".jarvis-previous-" in p.name for p in trashed))


class RunProducedFilesTests(unittest.TestCase):
    def test_reports_files_written_into_workspace(self):
        import shutil as _sh
        if not _sh.which("bwrap"):
            self.skipTest("bwrap yok")
        with tempfile.TemporaryDirectory() as td:
            home, ws = Path(td) / "h", Path(td) / "ws"
            ws.mkdir()
            dest = ext.install_root(home) / "Owner-Tool" / "1"
            (dest / "bin").mkdir(parents=True)
            (dest / ".yaver-release.json").write_text(json.dumps({"repo": "Owner/Tool", "tag": "1"}))
            tool = dest / "bin" / "tool"
            _sh.copy("/usr/bin/touch", tool)
            res = ext.run_user_release("Owner/Tool", [str(ws / "out.pdf")], home=home, workspace_root=ws)
            self.assertTrue(res["ok"], res)
            self.assertEqual([Path(d["path"]).name for d in res["produced_files"]], ["out.pdf"])
            self.assertIn("out.pdf", res["summary"])


class RootExplicitReleaseNegationTests(unittest.TestCase):
    """Root V2: an explicit request skips the approval card, an explicit prohibition never does."""

    def test_positive_requests_with_noun_or_infinitive_forms(self):
        from yaver_linux.agent.policy import user_explicitly_authorized_user_release as auth
        repo = {"repo": "jubalh/nudoku"}
        self.assertTrue(auth("nudoku'yu kurmanı istiyorum", "packages.install_user_release", repo))
        self.assertTrue(auth("Kurmadan önce lisansa bak, sonra nudoku'yu kur", "packages.install_user_release", repo))
        self.assertTrue(auth("nudoku için güncelleme var mı bak, varsa güncelle", "packages.update_user_release", repo))
        self.assertTrue(auth("nudoku'yu cairo ile yeniden derle; derleme kum havuzunda olsun",
                             "packages.build_user_release_from_source", repo))
        self.assertTrue(auth("nudoku'yu kaldırmanı istiyorum", "packages.remove_user_release", repo))

    def test_prohibitions_still_require_approval(self):
        from yaver_linux.agent.policy import user_explicitly_authorized_user_release as auth
        repo = {"repo": "jubalh/nudoku"}
        for q, cap in (("nudoku'yu kurma, sadece lisansına bak", "packages.install_user_release"),
                       ("nudoku hakkında bilgi ver ama kurmayın", "packages.install_user_release"),
                       ("nudoku'yu derleme.", "packages.build_user_release_from_source"),
                       ("nudoku'yu güncelleme!", "packages.update_user_release"),
                       ("nudoku kalsın, kaldırma", "packages.remove_user_release"),
                       ("nudoku: do not install it", "packages.install_user_release")):
            self.assertFalse(auth(q, cap, repo), q)


class EnglishNegationTests(unittest.TestCase):
    def test_english_prohibitions(self):
        from yaver_linux.agent.policy import user_explicitly_authorized_user_release as auth
        repo = {"repo": "jubalh/nudoku"}
        self.assertFalse(auth("check nudoku but do not update it", "packages.update_user_release", repo))
        self.assertFalse(auth("nudoku: don't remove", "packages.remove_user_release", repo))


class RunOutputDirTests(unittest.TestCase):
    """Live nudoku: `-p file.pdf` exited 0 but the PDF vanished in the read-only sandbox's tmpfs."""

    def _install_tool(self, home, real="/usr/bin/touch"):
        import shutil as _sh
        dest = ext.install_root(home) / "Owner-Tool" / "1"
        (dest / "bin").mkdir(parents=True)
        (dest / ".yaver-release.json").write_text(json.dumps({"repo": "Owner/Tool", "tag": "1"}))
        _sh.copy(real, dest / "bin" / "tool")

    def test_output_dir_receives_new_files_without_overwriting(self):
        import shutil as _sh
        if not _sh.which("bwrap"):
            self.skipTest("bwrap yok")
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            docs = home / "Belgeler"
            docs.mkdir()
            (docs / "out.pdf").write_bytes(b"USER DATA")
            self._install_tool(home)
            res = ext.run_user_release("Owner/Tool", ["out.pdf", "yeni.pdf"], home=home, output_dir="~/Belgeler")
            self.assertTrue(res["ok"], res)
            self.assertEqual((docs / "out.pdf").read_bytes(), b"USER DATA")  # never overwritten
            self.assertTrue((docs / "out (2).pdf").exists() and (docs / "yeni.pdf").exists())
            self.assertEqual(sorted(Path(d["path"]).name for d in res["produced_files"]), ["out (2).pdf", "yeni.pdf"])
            self.assertFalse([p for p in docs.iterdir() if p.name.startswith(".jarvis-run-")])

    def test_output_dir_validation(self):
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            (home / ".ssh").mkdir()
            (home / "Belgeler").mkdir()
            for bad in ("~/.ssh", str(home), "/etc", "~/Yok"):
                with self.assertRaises(ext.ExternalSourceError, msg=bad):
                    ext.user_output_dir(bad, home=home)
            self.assertEqual(ext.user_output_dir("~/Belgeler", home=home), (home / "Belgeler").resolve())

    def test_readonly_hint_when_file_argument_without_output_dir(self):
        import shutil as _sh
        if not _sh.which("bwrap"):
            self.skipTest("bwrap yok")
        with tempfile.TemporaryDirectory() as td:
            home = Path(td)
            self._install_tool(home, real="/usr/bin/true")
            res = ext.run_user_release("Owner/Tool", ["-p", "x.pdf"], home=home)
            self.assertIn("output_dir", res["summary"])
