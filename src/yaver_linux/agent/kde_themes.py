"""Look at, install, apply and take back complete desktop themes from the KDE Store.

A global theme is mostly a recipe: `contents/defaults` names a colour scheme, a Plasma style, a window decoration,
icons and a cursor, and its metadata lists the store items that contain them. Everything here is read from the
packages themselves, so it works for any theme. Files go only to the user's data folder, existing folders are never
overwritten, and nothing from a package is executed during installation.
"""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import shutil
import tarfile
import tempfile
import time
import xml.etree.ElementTree as ET
import zipfile
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..security import PolicyError

PART_TR = {
    "global_theme": "Genel tema (bütün görünümü belirler)", "color_scheme": "Renk şeması (uygulama ve pencere renkleri)",
    "plasma_style": "Plasma stili (panel ve menülerin çizimi)", "window_decoration": "Pencere süslemesi (başlık çubuğu ve düğmeler)",
    "icon_theme": "Simge teması", "cursor_theme": "İmleç teması", "wallpaper": "Duvar kâğıdı",
}
# Where the desktop looks for each part, below the user's data folder.
FOLDER = {"global_theme": "plasma/look-and-feel", "color_scheme": "color-schemes", "plasma_style": "plasma/desktoptheme",
          "window_decoration": "aurorae/themes", "icon_theme": "icons", "cursor_theme": "icons", "wallpaper": "wallpapers"}
# The recipe's settings file, group and key for each part.
RECIPE = {"color_scheme": ("kdeglobals", "General", "ColorScheme"), "plasma_style": ("plasmarc", "Theme", "name"),
          "window_decoration": ("kwinrc", "org.kde.kdecoration2", "theme"), "icon_theme": ("kdeglobals", "Icons", "Theme"),
          "cursor_theme": ("kcminputrc", "Mouse", "cursorTheme")}
SOURCE_KIND = {"colorschemes": "color_scheme", "plasma-themes": "plasma_style", "aurorae": "window_decoration",
               "window-decorations": "window_decoration", "icons": "icon_theme", "xcursor": "cursor_theme",
               "wallpaper": "wallpaper"}  # names of the desktop's own store sources (/usr/share/knsrcfiles)
STATE_KEYS = (
    ("kdeglobals", "General", "ColorScheme"), ("kdeglobals", "General", "AccentColor"), ("kdeglobals", "Icons", "Theme"),
    ("kdeglobals", "KDE", "widgetStyle"), ("kdeglobals", "KDE", "LookAndFeelPackage"), ("plasmarc", "Theme", "name"),
    ("kwinrc", "org.kde.kdecoration2", "theme"), ("kwinrc", "org.kde.kdecoration2", "library"),
    ("kwinrc", "org.kde.kdecoration2", "ButtonsOnLeft"), ("kwinrc", "org.kde.kdecoration2", "ButtonsOnRight"),
    ("kwinrc", "org.kde.kdecoration2", "BorderSize"), ("kwinrc", "org.kde.kdecoration2", "BorderSizeAuto"),
    ("kwinrc", "WindowSwitcher", "LayoutName"), ("kwinrc", "DesktopSwitcher", "LayoutName"),
    ("kcminputrc", "Mouse", "cursorTheme"), ("kcminputrc", "Mouse", "cursorSize"),
    ("ksplashrc", "KSplash", "Engine"), ("ksplashrc", "KSplash", "Theme"))
ID_RE = re.compile(r"[\w .+()\[\]&-]{1,120}")
AURORAE = "__aurorae__svg__"
MAX_FILES, MAX_BYTES, MAX_DOWNLOAD = 60_000, 600 * 1024 * 1024, 120 * 1024 * 1024
CACHE_BYTES, CACHE_S, DISK_BYTES = 60 * 1024 * 1024, 900.0, 200 * 1024 * 1024


@dataclass(frozen=True)
class Part:
    kind: str
    id: str
    path: Path

    @property
    def value(self) -> str:
        """The name the desktop uses for this part."""
        return AURORAE + self.id if self.kind == "window_decoration" else self.id


def read_ini(text: str) -> dict[str, dict[str, str]]:
    """KDE config text: `[a][b]` groups, no interpolation, later keys win."""
    out: dict[str, dict[str, str]] = {}
    group = ""
    for line in str(text).splitlines():
        line = line.strip()
        if line.startswith("[") and line.endswith("]"):
            group = line[1:-1]
        elif "=" in line and not line.startswith("#"):
            key, value = line.split("=", 1)
            out.setdefault(group, {})[key.strip()] = value.strip()
    return out


def unpack(data: bytes, name: str, dest: Path) -> None:
    """Unpack below `dest` only. Links may point only inside it; size and count are bounded before writing."""
    def within(files: int, size: int) -> None:
        if files > MAX_FILES or size > MAX_BYTES:
            raise PolicyError("Tema arşivi izinli boyut sınırını aşıyor.")

    stream = io.BytesIO(data)
    try:
        if zipfile.is_zipfile(stream):
            with zipfile.ZipFile(stream) as z:
                infos = z.infolist()
                within(len(infos), sum(i.file_size for i in infos))
                if any(i.filename.startswith(("/", "\\")) or ".." in Path(i.filename).parts for i in infos):
                    raise PolicyError("Tema arşivi klasör dışına yazmaya çalışıyor; reddedildi.")
                z.extractall(dest)
            return
        stream.seek(0)
        with tarfile.open(fileobj=stream) as t:
            members = t.getmembers()
            within(len(members), sum(m.size for m in members))
            t.extractall(dest, members=members, filter="data")
    except (tarfile.FilterError, tarfile.ReadError, zipfile.BadZipFile, EOFError, OSError) as exc:
        suffix = Path(name).suffix.casefold()
        if suffix in (".colors", ".png", ".jpg", ".jpeg", ".webp") and isinstance(exc, tarfile.ReadError):
            (dest / Path(name).name).write_bytes(data)  # a single file, not an archive
            return
        raise PolicyError(f"Tema arşivi açılamadı ({Path(name).name}): {type(exc).__name__}.") from exc


def _metadata(folder: Path) -> dict[str, Any]:
    try:
        data = json.loads((folder / "metadata.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def find_parts(root: Path, depth: int = 5, name: str = "") -> list[Part]:
    """What an unpacked package really contains, judged by its files and not by its title.

    `name`: the archive's own name, for packages whose files lie at the top without a folder."""
    name = name or root.name
    names = {p.name for p in root.iterdir()}
    meta = _metadata(root)
    plugin = str((meta.get("KPlugin") or {}).get("Id") or "").strip()
    structure = str(meta.get("KPackageStructure") or "")
    if structure == "Plasma/LookAndFeel" or (root / "contents/defaults").is_file():
        return [Part("global_theme", plugin or name, root)]
    if structure == "Wallpaper/Images" or (root / "contents/images").is_dir():
        return [Part("wallpaper", plugin or name, root)]
    if names & {"decoration.svg", "decoration.svgz"}:
        return [Part("window_decoration", name, root)]
    if "index.theme" in names:
        return [Part("cursor_theme" if "cursors" in names else "icon_theme", name, root)]
    if names & {"metadata.json", "metadata.desktop"} and names & {"widgets", "dialogs", "colors", "plasmarc"}:
        return [Part("plasma_style", plugin or name, root)]
    out = [Part("color_scheme", p.stem, p) for p in sorted(root.glob("*.colors")) if p.is_file()]
    if depth:
        for child in sorted(root.iterdir()):
            if child.is_dir() and not child.is_symlink():
                out += find_parts(child, depth - 1)
    return out


def _rgb(value: str) -> tuple[int, int, int] | None:
    if m := re.fullmatch(r"#?([0-9a-fA-F]{6})", value.strip()):
        return tuple(int(m[1][i:i + 2], 16) for i in (0, 2, 4))
    numbers = re.findall(r"\d+", value)
    return tuple(min(255, int(n)) for n in numbers[:3]) if len(numbers) >= 3 else None


def describe_colors(text: str) -> dict[str, Any]:
    ini = read_ini(text)
    found = {label: _rgb(ini.get(group, {}).get(key, "")) for label, group, key in (
        ("pencere", "Colors:Window", "BackgroundNormal"), ("içerik", "Colors:View", "BackgroundNormal"),
        ("yazı", "Colors:Window", "ForegroundNormal"), ("vurgu", "Colors:Selection", "BackgroundNormal"),
        ("başlık", "WM", "activeBackground"))}
    out: dict[str, Any] = {k: "#%02x%02x%02x" % v for k, v in found.items() if v}
    if window := found["pencere"]:
        light = round((0.2126 * window[0] + 0.7152 * window[1] + 0.0722 * window[2]) / 2.55)
        out["parlaklık_yüzde"] = light  # 0 black, 100 white: lets "daha koyu" be answered with a fact
        out["tür"] = "koyu" if light < 45 else "açık"
    return out


def describe_decoration(folder: Path) -> dict[str, Any]:
    """Title bar facts from the decoration's own files."""
    rc = next((p for p in folder.glob("*rc") if p.is_file()), None)
    ini = read_ini(rc.read_text(encoding="utf-8", errors="replace")) if rc else {}
    general, layout = ini.get("General", {}), ini.get("Layout", {})
    buttons = sorted({p.stem for p in folder.glob("*.svg*")} & {
        "close", "maximize", "minimize", "restore", "alldesktops", "keepabove", "keepbelow", "shade", "help"})
    edges = [layout.get(k, "") for k in ("BorderLeft", "BorderRight", "BorderBottom")]
    out = {"başlık_yüksekliği_px": layout.get("TitleHeight", ""), "düğme_boyutu_px": layout.get("ButtonWidth", ""),
           "kenarlık_px (sol, sağ, alt)": ", ".join(e or "0" for e in edges), "düğmeler": buttons,
           "sol_düğmeler": general.get("LeftButtons", ""), "sağ_düğmeler": general.get("RightButtons", ""),
           "başlık_hizası": general.get("TitleAlignment", "")}
    return {k: v for k, v in out.items() if v not in ("", [])}


def audit(part: Part, dangerous: re.Pattern) -> None:
    """Refuse native code and risky scripts in a part that the desktop would load."""
    files = [part.path] if part.path.is_file() else [p for p in part.path.rglob("*") if p.is_file() and not p.is_symlink()]
    for path in files:
        with path.open("rb") as f:
            if f.read(4) == b"\x7fELF":
                raise PolicyError(f"Tema derlenmiş program içeriyor ({path.name}); kurulmadı.")
        if path.suffix.casefold() in (".qml", ".js", ".mjs"):
            if m := dangerous.search(path.read_text(encoding="utf-8", errors="ignore")):
                raise PolicyError(f"Tema güvenlik taramasından geçemedi ({path.name}: {m.group(0)[:40]}); kurulmadı.")


class ThemeStore:
    """Works on a KdePersonalizationService for store access, settings, commands and undo records."""

    def __init__(self, service: Any):
        self.kde = service
        self._cache: dict[str, tuple[float, Any]] = {}

    # ---- store ----
    @property
    def data_home(self) -> Path:
        raw = os.environ.get("XDG_DATA_HOME", "").strip()
        return Path(raw) if raw.startswith("/") else Path.home() / ".local/share"

    def _cached(self, key: str, load) -> Any:
        now = time.monotonic()
        self._cache = {k: v for k, v in self._cache.items() if now - v[0] < CACHE_S}
        if key not in self._cache:
            value = load()
            held = sum(len(v) for _t, v in self._cache.values() if isinstance(v, bytes))
            if isinstance(value, bytes) and held + len(value) > CACHE_BYTES:
                return value
            self._cache[key] = (now, value)
        return self._cache[key][1]

    def _stored(self, key: str, max_age: float, load) -> bytes:
        """Store answers kept on disk, so comparing and then installing does not ask the store for the same bytes again.

        Only what the store itself sent is kept; unpacking repeats every safety check."""
        root = getattr(self.kde, "_store_cache_dir", None)
        if root is None:
            return load()
        path = Path(root) / hashlib.sha256(key.encode()).hexdigest()
        try:
            if not path.is_symlink() and time.time() - path.stat().st_mtime < max_age:
                return path.read_bytes()
        except OSError:
            pass
        data = load()
        try:
            Path(root).mkdir(parents=True, exist_ok=True, mode=0o700)
            fd, tmp = tempfile.mkstemp(dir=root)
            with os.fdopen(fd, "wb") as out:
                out.write(data)
            os.replace(tmp, path)
            kept, total = sorted((p for p in Path(root).iterdir() if p.is_file()), key=lambda p: -p.stat().st_mtime), 0
            for p in kept:
                total += p.stat().st_size
                if total > DISK_BYTES:
                    p.unlink(missing_ok=True)
        except OSError:
            pass  # a full or read-only disk only means no cache
        return data

    def item(self, content_id: str) -> dict[str, Any]:
        cid = str(content_id or "").strip()
        if not re.fullmatch(r"\d{1,12}", cid):
            raise PolicyError("Geçersiz KDE Store içerik kimliği (yalnız sayı).")

        def load():
            raw = self._stored("item:" + cid, 3600.0, lambda: self.kde._fetch_store_bytes(
                f"https://api.kde-look.org/ocs/v1/content/data/{cid}", max_bytes=1024 * 1024, timeout=12.0))
            if re.search(rb"<!(?:DOCTYPE|ENTITY)", raw[:4096], re.I):
                raise PolicyError("KDE Store yanıtı güvenlik doğrulamasından geçemedi.")
            el = ET.fromstring(raw).find(".//content")
            if el is None:
                raise PolicyError(f"KDE Store üzerinde içerik #{cid} bulunamadı.")
            text = lambda tag, limit: re.sub(r"\s+", " ", re.sub(r"<[^>]+>|\[/?\w+[^\]]*\]", " ", str(el.findtext(tag) or ""))).strip()[:limit]
            files = [(text(f"downloadname{i}", 160), str(el.findtext(f"downloadlink{i}") or "").strip()) for i in range(1, 40)]
            return {
                "content_id": cid, "title": text("name", 120), "typename": text("typename", 80), "author": text("personid", 80),
                "license": text("license", 80) or "belirtilmemiş", "updated": text("changed", 10), "description": text("description", 700),
                "downloads": int(text("downloads", 12) or 0), "score": int(text("score", 6) or 0),
                "url": f"https://store.kde.org/p/{cid}",
                "previews": [u for i in range(1, 9) if (u := str(el.findtext(f"previewpic{i}") or "").strip()).startswith("https://")
                             and self.kde._is_trusted_store_url(u)],
                "files": [(n or Path(u).name, u) for n, u in files if u.startswith("https://")],
            }
        return self._cached("item:" + cid, load)

    def _choose(self, item: dict[str, Any], wanted: str = "", file_name: str = "") -> list[tuple[str, str]]:
        """Downloads worth trying, best first: the named file, then the one called like the wanted part, then the newest."""
        plain = lambda s: re.sub(r"[^a-z0-9]", "", str(s).casefold())
        files = list(reversed(item["files"]))
        if file_name:
            files = [f for f in files if f[0] == file_name]
            if not files:
                raise PolicyError(f"“{item['title']}” içinde {file_name} dosyası yok. Dosyalar: {[n for n, _u in item['files']][:12]}")
        target = plain(wanted)
        stem = lambda n: plain(re.sub(r"\.(tar\.\w+|\w+)$", "", n))
        return sorted(files, key=lambda f: 0 if target and stem(f[0]) == target else 1 if target and target in stem(f[0]) else 2)

    def _open(self, item: dict[str, Any], file: tuple[str, str], into: Path) -> list[Part]:
        # The link carries a one-time token; content, file name and change date identify the file itself.
        name = f"file:{item.get('content_id')}:{file[0]}:{item.get('updated')}"
        fetch = lambda: self.kde._fetch_store_bytes(file[1], max_bytes=MAX_DOWNLOAD, timeout=40.0)
        data = self._cached("file:" + file[1].split("?")[0], lambda: self._stored(name, 30 * 86400.0, fetch) if item.get("updated") else fetch())
        folder = Path(tempfile.mkdtemp(dir=into))
        unpack(data, file[0], folder)
        return find_parts(folder, name=re.sub(r"\.(tar\.\w+|\w+)$", "", Path(file[0]).name))

    def _collect(self, item: dict[str, Any], into: Path, wanted: str = "", file_name: str = "", tries: int = 3) -> list[Part]:
        parts: list[Part] = []
        for file in self._choose(item, wanted, file_name)[:tries]:
            parts = self._open(item, file, into)
            if parts and (not wanted or any(p.value == wanted or p.id == wanted for p in parts)):
                return parts
        return parts

    @staticmethod
    def recipe(theme: Part) -> dict[str, str]:
        try:
            ini = read_ini((theme.path / "contents/defaults").read_text(encoding="utf-8", errors="replace"))
        except OSError:
            ini = {}
        out = {kind: ini.get(f"{f}][{g}", {}).get(k, "") for kind, (f, g, k) in RECIPE.items()}
        out["widget_style"] = ini.get("kdeglobals][KDE", {}).get("widgetStyle", "")
        return {k: v for k, v in out.items() if v}

    @staticmethod
    def dependencies(theme: Part) -> list[tuple[str, str]]:
        """(part kind, store id) for every dependency this module may install; login screens and others are left out."""
        raw = _metadata(theme.path).get("X-KPackage-Dependencies") or []
        out = []
        for entry in raw if isinstance(raw, list) else str(raw).split(","):
            m = re.fullmatch(r"kns://([\w-]+)\.knsrc/(?:api\.kde-look\.org|store\.kde\.org)/(\d{1,12})", str(entry).strip())
            if m and m[1] in SOURCE_KIND:
                out.append((SOURCE_KIND[m[1]], m[2]))
        return list(dict.fromkeys(out))[:10]

    # ---- look ----
    def inspect(self, content_ids: list[str]) -> dict[str, Any]:
        """Facts and pictures of up to four store themes. Nothing is installed."""
        ids = list(dict.fromkeys(str(c).strip() for c in content_ids if str(c).strip()))[:4]
        if not ids:
            raise PolicyError("İncelenecek tema kimliği verilmedi.")

        def one(cid: str) -> dict[str, Any]:
            try:
                return self._inspect_one(cid)
            except (PolicyError, OSError, ValueError, ET.ParseError) as exc:
                return {"content_id": cid, "error": str(exc)[:200]}
        with ThreadPoolExecutor(4) as pool:
            themes = list(pool.map(one, ids))
        good = [t for t in themes if "error" not in t]
        images: list[dict[str, Any]] = []
        seen_ids: set[str] = set()
        seen_urls: set[str] = set()
        seen_img_urls: set[str] = set()
        for t in good:
            previews = t.pop("previews", []) or []
            cid = str(t.get("content_id") or "").strip()
            src_url = str(t.get("url") or "").strip()
            if (cid and cid in seen_ids) or (src_url and src_url in seen_urls):
                continue
            primary = next((str(u).strip() for u in previews[:1] if str(u or "").strip()), "")
            if not primary or primary in seen_img_urls:
                continue
            if cid:
                seen_ids.add(cid)
            if src_url:
                seen_urls.add(src_url)
            seen_img_urls.add(primary)
            images.append({
                "image_url": primary,
                "source_url": src_url,
                "title": f"{t['title']} (KDE Store · {t['typename']})",
                "domain": "store.kde.org",
                "rights": "KDE Store önizleme görseli",
                "association": f"KDE Store ID: {cid}",
            })
        return {"ok": bool(good), "verified": bool(good), "themes": themes, "images": images, "installed": False,
                "error": "" if good else themes[0]["error"],
                "summary": "Mağaza paketlerinin gerçek içeriği incelendi; hiçbir şey kurulmadı.\n" + json.dumps(themes, ensure_ascii=False)[:6000]}

    @staticmethod
    def fact_line(theme: dict[str, Any]) -> str:
        """One short line of measured facts, for lists of search results."""
        if "error" in theme:
            return ""
        bits = []
        for part in theme["parts"]:
            if "colors" in part and not bits:
                c = part["colors"]
                bits.append(f"{c.get('tür', '')} (zemin parlaklığı %{c.get('parlaklık_yüzde', '?')}), pencere {c.get('pencere', '?')}, vurgu {c.get('vurgu', '?')}")
        for part in theme["parts"]:
            if bar := part.get("title_bar"):
                bits.append(f"başlık çubuğu {bar.get('başlık_yüksekliği_px', '?')} px, kenarlık {bar.get('kenarlık_px (sol, sağ, alt)', '?')}")
                break
        kinds = list(dict.fromkeys(p["part"].split(" (")[0] for p in theme["parts"]))
        bits.append("içerik: " + ", ".join(kinds))
        return "; ".join(bits) + (f"; {theme['note']}" if theme.get("note") else "")

    def _inspect_one(self, cid: str) -> dict[str, Any]:
        item = self.item(cid)
        out = {k: v for k, v in item.items() if k != "files"}
        out["files"] = [n for n, _u in item["files"]][-8:]
        with tempfile.TemporaryDirectory(prefix="yaver-tema-") as tmp:
            parts = self._collect(item, Path(tmp), tries=1)
            theme = next((p for p in parts if p.kind == "global_theme"), None)
            if theme is not None:
                out["recipe"] = self.recipe(theme)
                wanted = out["recipe"]
                deps = self.dependencies(theme)

                def dependency(dep):
                    kind, dep_id = dep
                    try:
                        dep_item = self.item(dep_id)
                        # Icons, cursors and wallpapers are large and their title says enough.
                        small = kind in ("color_scheme", "plasma_style", "window_decoration")
                        return kind, dep_item["title"], self._collect(dep_item, Path(tmp), wanted.get(kind, "")) if small else []
                    except (PolicyError, OSError, ValueError, ET.ParseError):
                        return kind, f"#{dep_id} (okunamadı)", []
                with ThreadPoolExecutor(4) as pool:
                    found = list(pool.map(dependency, deps))
                out["includes"] = [{"part": PART_TR[k], "store_title": t} for k, t, _p in found]
                parts = [theme] + [p for k, _t, ps in found for p in ps if p.kind == k and wanted.get(k, p.value) == p.value]
                if self.style_missing(wanted.get("widget_style", "")):
                    out["note"] = (f"Tema uygulama içi düğmeler için “{wanted['widget_style']}” motorunu istiyor; bu bilgisayarda "
                                   "kurulu değil. Diğer parçalar çalışır, düğme çizimi şimdiki hâliyle kalır.")
            out["parts"] = []
            for p in parts[:16]:
                entry: dict[str, Any] = {"part": PART_TR[p.kind], "name": p.id}
                colors = p.path if p.kind == "color_scheme" else p.path / "colors" if p.kind == "plasma_style" else None
                if colors is not None and colors.is_file():
                    entry["colors"] = describe_colors(colors.read_text(encoding="utf-8", errors="replace"))
                if p.kind == "window_decoration":
                    entry["title_bar"] = describe_decoration(p.path)
                out["parts"].append(entry)
        return out

    # ---- current look ----
    def _tool(self, *argv: str) -> tuple[int, str, str]:
        return self.kde._run(list(argv), timeout=25.0)

    @staticmethod
    def _listed(text: str) -> tuple[str, list[str]]:
        """(current, all) from the desktop's own `--list-themes` output: the current one carries a note in brackets."""
        rows = re.findall(r"^\s*\*\s+(.+?)\s*$", text, re.M)
        names = [re.sub(r"\s+\([^()]*\)$", "", r) if re.search(r"\s\([^()]*\)$", r) else r for r in rows]
        current = next((n for n, r in zip(names, rows) if n != r), "")
        return current, names

    def available(self, kind: str, value: str) -> bool:
        """Is this part really installed? A setting may name a theme that does not exist; the desktop then falls back."""
        if kind == "window_decoration":
            listed = re.findall(r"\(theme name: ([^()]+?)(?: - [^()]*)?\)", self._tool("/usr/lib/kwin-applywindowdecoration", "--list-themes")[1])
            return value in listed or not value.startswith(AURORAE)
        if kind in ("icon_theme", "cursor_theme"):
            roots = [self.data_home / "icons", Path.home() / ".icons", Path("/usr/share/icons"), Path("/usr/local/share/icons")]
            return any((r / value / ("cursors" if kind == "cursor_theme" else "index.theme")).exists() for r in roots)
        if kind == "plasma_style":
            return value == "default" or value in self._listed(self._tool("/usr/bin/plasma-apply-desktoptheme", "--list-themes")[1])[1]
        return kind != "color_scheme" or value in self.kde._list_color_schemes()[1]

    def current(self, kind: str) -> str:
        if kind == "color_scheme":
            return self.kde._list_color_schemes()[0] or self.kde._kread(*RECIPE[kind])
        if kind == "plasma_style":
            return self._listed(self._tool("/usr/bin/plasma-apply-desktoptheme", "--list-themes")[1])[0] or self.kde._kread(*RECIPE[kind], "default")
        if kind == "global_theme":
            return self.kde._kread("kdeglobals", "KDE", "LookAndFeelPackage", "org.kde.breeze.desktop")
        default = {"window_decoration": "Breeze", "icon_theme": "breeze", "cursor_theme": "breeze_cursors"}.get(kind, "")
        return self.kde._kread(*RECIPE[kind], default)

    def apply_part(self, kind: str, value: str) -> str:
        """Use the desktop's own tool for one part; returns an error text or ""."""
        tool = {"color_scheme": "/usr/bin/plasma-apply-colorscheme", "plasma_style": "/usr/bin/plasma-apply-desktoptheme",
                "window_decoration": "/usr/lib/kwin-applywindowdecoration", "icon_theme": "/usr/lib/plasma-changeicons",
                "cursor_theme": "/usr/bin/plasma-apply-cursortheme"}[kind]
        rc, out, err = self._tool(tool, value)
        if kind == "window_decoration":
            self.kde._kwin_reconfigure()
        return "" if rc == 0 else (err or out or "komut başarısız")[:200]

    def style_missing(self, style: str) -> bool:
        if not style or style.casefold() in ("breeze", "fusion", "windows"):
            return False
        want = re.sub(r"-dark$", "", style.casefold())
        roots = [Path(p) for p in ("/usr/lib/qt6/plugins/styles", "/usr/lib64/qt6/plugins/styles")]
        return not any(want in f.name.casefold() for r in roots if r.is_dir() for f in r.iterdir())

    def snapshot(self) -> dict[str, Any]:
        """Everything a theme changes: the user's own keys, the active parts and the folder of theme defaults."""
        keys = []
        for file, group, key in STATE_KEYS:
            existed, value = self.kde._kread_exact(file, group, key)
            own = self.kde._user_kconfig_has_key(file, group, key)
            keys.append([file, group, key, existed if own is None else own, value])
        defaults = self.kde._effective_config_dir() / "kdedefaults"
        files = {}
        if defaults.is_dir():
            files = {p.name: p.read_text(encoding="utf-8", errors="surrogateescape") for p in defaults.iterdir()
                     if p.is_file() and p.stat().st_size < 262_144}
        return {"keys": keys, "kdedefaults": files if defaults.is_dir() else None, "parts": {k: self.current(k) for k in (*RECIPE, "global_theme")}}

    def restore(self, state: dict[str, Any]) -> None:
        """Return to a snapshot and check every part."""
        folder, files = self.kde._effective_config_dir() / "kdedefaults", state.get("kdedefaults")
        if files is not None:
            folder.mkdir(parents=True, exist_ok=True)
        if folder.is_dir():
            for p in folder.iterdir():
                if p.is_file() and p.name not in (files or {}):
                    p.unlink()
            for name, text in (files or {}).items():
                if "/" not in name and name not in (".", ".."):
                    (folder / name).write_text(text, encoding="utf-8", errors="surrogateescape")
        parts = state.get("parts") or {}
        for kind in RECIPE:
            if parts.get(kind) and self.current(kind) != parts[kind]:
                self.apply_part(kind, parts[kind])
        for file, group, key, existed, value in state.get("keys") or []:
            self.kde._restore_kconfig(file, group, key, existed=bool(existed), value=str(value))
        self.kde._kwin_reconfigure()
        wrong = self._differs(parts)
        if wrong:
            raise PolicyError("Önceki görünümün şu parçaları doğrulanamadı: " + ", ".join(wrong))

    def _differs(self, wanted: dict[str, str], tries: int = 6) -> dict[str, str]:
        wrong: dict[str, str] = {}
        for attempt in range(tries):
            wrong = {k: now for k, v in wanted.items() if v and (now := self.current(k)) != v}
            if not wrong:
                break
            time.sleep(0.25 if attempt < tries - 1 else 0)
        return wrong

    # ---- install and apply ----
    def _place(self, part: Part, created: list[str]) -> bool:
        """Copy one part to the user's data folder. False when it was already there."""
        from .kde_personalize import _DANGEROUS_QML_RE
        if not ID_RE.fullmatch(part.id) or part.id in (".", ".."):
            raise PolicyError(f"Geçersiz tema adı: {part.id[:60]}")
        audit(part, _DANGEROUS_QML_RE)
        folder = self.data_home / FOLDER[part.kind]
        target = folder / (part.path.name if part.path.is_file() else part.id)
        if target.exists() or target.is_symlink():
            return False
        folder.mkdir(parents=True, exist_ok=True)
        if part.path.is_file():
            shutil.copyfile(part.path, target)
        else:
            skip = lambda _d, names: [n for n in names if n.casefold().endswith((".sh", ".py", ".exe"))]
            staging = folder / f".yaver-{os.getpid()}-{part.id}"
            try:
                shutil.copytree(part.path, staging, symlinks=True, ignore=skip)
                os.replace(staging, target)
            finally:
                shutil.rmtree(staging, ignore_errors=True)
        created.append(str(target))
        return True

    def install(self, content_id: str, *, file_name: str = "", only: list[str] | None = None, apply: bool = True) -> dict[str, Any]:
        item = self.item(content_id)
        keep = {k for k in only or [] if k in PART_TR}
        before, created, notes = self.snapshot(), [], []
        installed: list[Part] = []
        try:
            with tempfile.TemporaryDirectory(prefix="yaver-tema-") as tmp:
                parts = self._collect(item, Path(tmp), file_name=file_name, tries=1)
                if not parts:
                    raise PolicyError(f"“{item['title']}” paketinde kurulabilir tema parçası bulunamadı.")
                theme = next((p for p in parts if p.kind == "global_theme"), None)
                wanted = self.recipe(theme) if theme else {}
                if theme is not None:
                    def fetch(dep):
                        kind, dep_id = dep
                        if keep and kind not in keep:
                            return kind, [], ""
                        try:
                            return kind, self._collect(self.item(dep_id), Path(tmp), wanted.get(kind, "")), ""
                        except (PolicyError, OSError, ValueError, ET.ParseError) as exc:
                            return kind, [], f"{PART_TR[kind]} indirilemedi: {str(exc)[:120]}"
                    with ThreadPoolExecutor(4) as pool:
                        for kind, found, note in pool.map(fetch, self.dependencies(theme)):
                            parts += [p for p in found if p.kind == kind]
                            notes += [note] if note else []
                for part in {(p.kind, p.id): p for p in parts}.values():
                    if not keep or part.kind in keep:
                        self._place(part, created)
                        installed.append(part)
            chosen: dict[str, str] = {}
            if theme is None or keep:
                for part in installed:
                    if part.kind in RECIPE and (not wanted or wanted.get(part.kind) == part.value):
                        chosen.setdefault(part.kind, part.value)
                if theme is not None:
                    theme = None  # only some of its parts were asked for
            else:
                chosen = {k: v for k, v in wanted.items() if k in RECIPE}
            rows, applied = [], False
            if apply:
                if theme is None and not chosen:
                    raise PolicyError("Pakette uygulanabilecek tek bir tema parçası yok.")
                rows, missing = self._apply(theme, chosen, wanted.get("widget_style", ""), before)
                notes += missing
                applied = all(r["ok"] for r in rows)
        except BaseException:
            self._undo_files(created)
            if apply and self._differs(before["parts"], tries=1):
                self.restore(before)
            raise
        op_id = self.kde.undo_store.record(
            category="appearance", action="install_theme", description_tr=f"Tema: {item['title']}",
            before_state={"look": before if apply else None, "created": created},
            after_state={"content_id": item["content_id"], "title": item["title"], "parts": chosen if apply else {}}) if created or apply else ""
        lines = [f"“{item['title']}” " + ("kuruldu ve uygulandı." if applied else "kuruldu ama bazı parçaları uygulanmadı." if apply else "kuruldu, uygulanmadı.")]
        lines += [f"- {PART_TR[r['kind']]}: {r['value']} — {'etkin' if r['ok'] else 'etkin değil (şimdiki: ' + r['now'] + ')'}" for r in rows]
        lines += [f"- Not: {n}" for n in notes] + [f"Geri alma kaydı: {op_id}. Giriş ekranına dokunulmadı."]
        return {"ok": applied or not apply, "verified": applied or not apply, "op_id": op_id, "title": item["title"], "store_url": item["url"],
                "applied_parts": rows, "installed_parts": [{"kind": p.kind, "name": p.id} for p in installed], "new_folders": len(created),
                "notes": notes, "error": "" if applied or not apply else lines[0], "summary": "\n".join(lines)}

    def _apply(self, theme: Part | None, chosen: dict[str, str], style: str, before: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
        notes: list[str] = []
        wanted = dict(chosen)
        if theme is not None:
            # Without --resetLayout: panels, widgets and their positions stay as the user arranged them.
            rc, out, err = self._tool("/usr/bin/plasma-apply-lookandfeel", "-a", theme.id)
            if rc != 0:
                raise PolicyError(f"Genel tema uygulanamadı: {(err or out)[:200]}")
            wanted = {"global_theme": theme.id, **chosen}
        # Some recipes name a part that neither the package nor its sources contain: keep the present one and say so.
        for kind in [k for k, v in chosen.items() if not self.available(k, v)]:
            value = chosen[kind]
            chosen = {k: v for k, v in chosen.items() if k != kind}
            wanted.pop(kind)
            kept = self._keep_part(kind, before)
            notes.append(f"Tema “{value.removeprefix(AURORAE)}” adlı parçayı da anıyor ({PART_TR[kind]}) ama mağaza paketinde yok; "
                         + ("bu parça önceki hâlinde bırakıldı." if kept else f"önceki hâline döndürülemedi (şimdiki: {self.current(kind)})."))
        for kind in self._differs(chosen, tries=3 if theme else 1):
            if problem := self.apply_part(kind, chosen[kind]):
                notes.append(f"{PART_TR[kind]} uygulanamadı: {problem}")
        if theme is not None and self.style_missing(style):
            old = next((k for k in before["keys"] if k[2] == "widgetStyle"), None)
            self.kde._kwrite("kdeglobals", "KDE", "widgetStyle", str(old[4]) if old and old[3] and old[4] else "Breeze")
            notes.append(f"Tema “{style}” düğme motorunu istiyor; kurulu olmadığı için uygulama içi düğmeler önceki stilde kaldı.")
        wrong = self._differs(wanted)
        return [{"kind": k, "value": v, "now": wrong.get(k, v), "ok": k not in wrong} for k, v in wanted.items()], notes

    def _keep_part(self, kind: str, before: dict[str, Any]) -> bool:
        """Put one part back to what it was. The tool may not know the old name (Breeze is listed translated): then write the keys."""
        old = before["parts"][kind]
        if not self._differs({kind: old}, tries=1):
            return True
        self.apply_part(kind, old)
        if self._differs({kind: old}, tries=1):
            file, group, key = RECIPE[kind][:3]
            for f, g, k, _existed, value in before["keys"]:
                if (f, g) == (file, group) and value and k != key:
                    self.kde._kwrite(f, g, k, str(value))
            if kind == "window_decoration" and not old.startswith(AURORAE) and not any(
                    k == "library" and v for f, g, k, _e, v in before["keys"] if (f, g) == (file, group)):
                self.kde._kwrite(file, group, "library", "org.kde.breeze")
            self.kde._kwrite(file, group, key, old)
            self.kde._kwin_reconfigure()
        return not self._differs({kind: old})

    def _undo_files(self, created: list[str]) -> None:
        roots = [self.data_home / f for f in set(FOLDER.values())]
        for raw in created:
            path = Path(raw)
            if path.parent in roots and not path.is_symlink():
                shutil.rmtree(path, ignore_errors=True) if path.is_dir() else path.unlink(missing_ok=True)

    def undo(self, before: dict[str, Any]) -> None:
        if before.get("look"):
            self.restore(before["look"])
        self._undo_files(list(before.get("created") or []))
