"""Real, workspace-restricted local MCP JSON-RPC 2.0 stdio filesystem server.

Implements MCP protocol versions 2025-03-26 / 2024-11-05 over stdio, strictly confined to
an explicit `--root <directory>` boundary (zero access outside root, no symlinks, no hidden dirs).
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

SUPPORTED_VERSIONS = ("2025-03-26", "2024-11-05")


def _safe_resolve(root: Path, rel: str) -> Path:
    if not rel or rel in (".", "/"):
        return root
    p = Path(rel)
    if p.is_absolute() or ".." in p.parts:
        raise ValueError("Çalışma alanı dışı veya üst dizin geçişli yol reddedildi.")
    cand = (root / p).resolve(strict=False)
    cand.relative_to(root)
    if any(part.startswith(".") for part in cand.relative_to(root).parts):
        raise ValueError("Gizli dosya/dizin erişimi kapalı.")
    if (root / p).is_symlink():
        raise ValueError("Sembolik bağlantılar reddedildi.")
    return cand


def main() -> int:
    parser = argparse.ArgumentParser(description="Yaver scoped local MCP filesystem server")
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    if not root.is_dir():
        return 2

    tools = [
        {
            "name": "list_dir",
            "description": "İzinli geçici çalışma alanındaki dosya ve klasörleri listeler (salt okunur).",
            "inputSchema": {
                "type": "object",
                "properties": {"path": {"type": "string", "maxLength": 200}},
                "additionalProperties": False,
            },
        },
        {
            "name": "read_file",
            "description": "İzinli çalışma alanındaki küçük metin dosyasını okur (salt okunur).",
            "inputSchema": {
                "type": "object",
                "required": ["path"],
                "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 200}},
                "additionalProperties": False,
            },
        },
        {
            "name": "search_files",
            "description": "İzinli çalışma alanında ada göre dosya arar (salt okunur).",
            "inputSchema": {
                "type": "object",
                "required": ["query"],
                "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 100}},
                "additionalProperties": False,
            },
        },
    ]

    def reply(req_id, result=None, error=None):
        msg = {"jsonrpc": "2.0", "id": req_id}
        if error is not None:
            msg["error"] = error
        else:
            msg["result"] = result
        sys.stdout.write(json.dumps(msg, ensure_ascii=False) + "\n")
        sys.stdout.flush()

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            continue
        req_id = req.get("id")
        method = req.get("method", "")
        params = req.get("params") or {}

        if method == "initialize":
            client_ver = str(params.get("protocolVersion") or "2024-11-05")
            negotiated = client_ver if client_ver in SUPPORTED_VERSIONS else SUPPORTED_VERSIONS[0]
            reply(
                req_id,
                {
                    "protocolVersion": negotiated,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "yaver-local-fs-mcp", "version": "1.0.0"},
                },
            )
        elif method == "notifications/initialized":
            continue
        elif method == "tools/list":
            reply(req_id, {"tools": tools})
        elif method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments") or {}
            try:
                if tname == "list_dir":
                    target = _safe_resolve(root, str(targs.get("path", "")))
                    if not target.is_dir():
                        raise ValueError("Klasör bulunamadı.")
                    entries = [
                        f"{e.name}/" if e.is_dir() else f"{e.name} ({e.stat().st_size} B)"
                        for e in sorted(target.iterdir())[:100]
                        if not e.name.startswith(".") and not e.is_symlink()
                    ]
                    reply(req_id, {"content": [{"type": "text", "text": "\n".join(entries) or "(boş)"}]})
                elif tname == "read_file":
                    target = _safe_resolve(root, str(targs["path"]))
                    if not target.is_file():
                        raise ValueError("Dosya bulunamadı.")
                    text = target.read_bytes()[:32768].decode("utf-8", errors="replace")
                    reply(req_id, {"content": [{"type": "text", "text": text}]})
                elif tname == "search_files":
                    needle = str(targs["query"]).casefold()
                    found = []
                    for p in sorted(root.rglob("*"))[:500]:
                        if p.is_symlink() or any(part.startswith(".") for part in p.relative_to(root).parts):
                            continue
                        if needle in p.name.casefold():
                            found.append(str(p.relative_to(root)))
                            if len(found) >= 25:
                                break
                    reply(req_id, {"content": [{"type": "text", "text": "\n".join(found) or "Eşleşme yok."}]})
                else:
                    reply(req_id, error={"code": -32601, "message": f"Bilinmeyen araç: {tname}"})
            except Exception as exc:
                reply(req_id, {"isError": True, "content": [{"type": "text", "text": str(exc)}]})
        elif req_id is not None:
            reply(req_id, error={"code": -32601, "message": f"Bilinmeyen yöntem: {method}"})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
