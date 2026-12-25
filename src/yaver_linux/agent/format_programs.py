"""Which program opens a kind of file: the installed ones first, then those the distribution's own catalogue names.

Both answers come from files on this computer (the menu entries and AppStream): no network, no model call, and the user's
file is never opened, only its name is looked at. Nothing is installed from here.
"""
from __future__ import annotations

import mimetypes
from pathlib import Path
import re
from typing import Any

from ..security import PolicyError
from .contracts import CapabilitySpec, RiskLevel
from .system_ops import run_safe_argv

APPSTREAM = "/usr/bin/appstreamcli"
_MIME = re.compile(r"[a-z0-9][a-z0-9.+-]{0,60}/[a-z0-9][a-z0-9.+-]{0,100}")
_EXTENSION = re.compile(r"\.?([a-z0-9][a-z0-9_+-]{0,15})")


def mime_type(kind: str) -> str:
    """The MIME type behind "image/heic", ".heic", "heic" or "photo.heic"."""
    text = str(kind or "").strip().casefold()
    if _MIME.fullmatch(text) and not mimetypes.guess_type(text)[0]:
        return text
    name = Path(text).name
    ending = name.rpartition(".")[2]
    if not _EXTENSION.fullmatch(ending):
        raise PolicyError("Dosya türünü uzantısıyla (.heic) veya MIME adıyla (image/heic) yaz.")
    # The desktop's own table knows far more endings than Python's.
    for table in (Path("/usr/share/mime/globs2"), Path("/usr/local/share/mime/globs2")):
        try:
            for line in table.read_text(encoding="utf-8").splitlines():
                weight, _, rest = line.partition(":")
                mime, _, glob = rest.partition(":")
                if weight.isdigit() and glob.split(":")[0].casefold() == "*." + ending:
                    return mime
        except OSError:
            continue
    found = mimetypes.guess_type("x." + ending)[0]
    if not found:
        raise PolicyError(f".{ending} uzantısının türü bu bilgisayarda tanımlı değil; web.search ile hangi programın dosyası olduğunu bul.")
    return found


def installed_for(mime: str, registry: Any) -> list[dict[str, str]]:
    """Startable programs whose menu entry names this type. The entries themselves are read: KDE keeps no mimeinfo.cache."""
    out: dict[str, dict[str, str]] = {}
    for row in registry.discover():
        name = str(row.get("id") or "")
        if not row.get("launchable") or name in out:
            continue
        for root in registry.roots:
            try:
                text = (Path(root) / name).read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            types = re.search(r"^MimeType\s*=(.*)$", text.partition("[Desktop Action")[0], re.M)
            if types and mime in {x.strip().casefold() for x in types[1].split(";")}:
                out[name] = {"id": name, "name": str(row.get("name") or name)}
            break
    return list(out.values())


def catalogue_for(mime: str, *, run=run_safe_argv, cancel_event=None) -> list[dict[str, str]] | None:
    """Programs the distribution offers for this type; None when there is no catalogue to ask."""
    if not Path(APPSTREAM).is_file():
        return None
    try:  # the first question after a catalogue update builds an index and takes many seconds
        answer = run([APPSTREAM, "what-provides", "mediatype", mime], timeout_s=30.0, cancel_event=cancel_event)
    except PolicyError:
        if cancel_event is not None and cancel_event.is_set():
            raise
        return None
    out: list[dict[str, str]] = []
    for block in re.split(r"^---\s*$", str(answer.get("output") or ""), flags=re.M):
        lines = [line.partition(": ") for line in block.strip().splitlines()]
        # Field names are translated, their order is not: identifier, name, summary, package.
        if len(lines) < 4 or "[desktop-application]" not in lines[0][2] or not re.fullmatch(r"[a-z0-9][a-z0-9.+_-]*", lines[3][2].strip()):
            continue
        row = {"name": lines[1][2].strip(), "summary": lines[2][2].strip()[:160], "package": lines[3][2].strip()}
        if row["package"] not in {x["package"] for x in out}:
            out.append(row)
    return out


def find_programs(kind: str, registry: Any, *, run=run_safe_argv, cancel_event=None) -> dict[str, Any]:
    mime = mime_type(kind)
    installed = installed_for(mime, registry)
    offered = catalogue_for(mime, run=run, cancel_event=cancel_event)
    have = {x["name"].casefold() for x in installed}
    new = [x for x in offered or [] if x["name"].casefold() not in have][:8]
    lines = [f"{mime} dosyaları:"]
    lines.append("• Bu bilgisayarda açabilen: " + (", ".join(f"{x['name']} ({x['id']})" for x in installed[:8]) or "yok") + ".")
    if offered is None:
        lines.append("• Yazılım kataloğu (AppStream) burada yok veya yanıt vermedi; depo adaylarını packages.discover_sources ile ara.")
    elif new:
        lines.append("• Dağıtımın kataloğunda, kurulu görünmeyen: " + "; ".join(f"{x['name']} (paket: {x['package']}) – {x['summary']}" for x in new) + ".")
    else:
        lines.append("• Dağıtımın kataloğunda başka program yok.")
    if installed:
        lines.append("Sıradaki yol: desktop.open_path ile bu programlardan birinde aç.")
    elif new:
        lines.append("Sıradaki yol: packages.prepare_install ile hazırla; kullanıcı kurulum istemediyse yalnız öner.")
    return {"ok": True, "verified": True, "mime": mime, "installed": installed[:20], "available": new,
            "catalogue": offered is not None, "summary": "\n".join(lines)}


def register(registry: Any, desktop: Any) -> None:
    registry.register(CapabilitySpec(
        name="packages.find_for_format", title_tr="Dosya türünü açan programları bul", category="packages", risk=RiskLevel.READ_ONLY,
        description_tr="Bir dosya türünü (.heic, image/heic) açabilen kurulu programları ve dağıtımın kataloğundaki adayları listeler; Yaver'in kendi aracı biçimi desteklemediğinde kullan.",
        input_schema={"type": "object", "required": ["kind"], "properties": {"kind": {"type": "string", "minLength": 1, "maxLength": 200}}, "additionalProperties": False},
        handler=lambda p, ctx, h: find_programs(str(p["kind"]), desktop.desktop_registry, cancel_event=h.cancel_event),
        read_only=True, idempotent=True, source="packages",
    ))
