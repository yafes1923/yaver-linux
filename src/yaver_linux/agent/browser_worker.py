"""Isolated ephemeral browser automation worker (off-the-record QtWebEngineCore subprocess).

Security boundaries:
- Uses an ephemeral in-memory QWebEngineProfile() with zero cookies/storage persisted and zero
  access to the user's personal Brave/Firefox/Chrome profiles or credentials.
- Refuses password inputs, CAPTCHA/anti-bot challenges, file://, javascript://, and data:// URLs.
- Terminates deterministically on `close` or stdin EOF so main Yaver memory returns to baseline.
"""
from __future__ import annotations

import json
import os
import sys
import threading
from urllib.parse import urlparse

# Ensure headless/offscreen execution inside isolated subprocess without popping visible windows
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "0")


def _url_allowed(url: str, allow_local_test: bool) -> tuple[bool, str]:
    parsed = urlparse(url.strip())
    if parsed.scheme not in ("http", "https"):
        return False, "Yalnız http veya https bağlantıları desteklenir."
    host = (parsed.hostname or "").lower()
    if not host:
        return False, "Geçersiz adres."
    is_local = host in ("127.0.0.1", "localhost", "::1")
    if is_local:
        if not allow_local_test:
            return False, "Yerel ağ/localhost adresleri yalnızca kontrollü test oturumunda izin verilir."
        return True, ""
    if parsed.scheme != "https":
        return False, "Dış siteler için yalnızca HTTPS adresleri kabul edilir."
    return True, ""


def main() -> int:
    from PySide6.QtCore import QCoreApplication, QEventLoop, QTimer, QUrl
    from PySide6.QtWidgets import QApplication
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineProfile

    # QApplication is required for QtWebEngineCore rendering pipeline
    qt_app = QApplication([sys.argv[0], "--disable-gpu"])
    profile = QWebEngineProfile()  # Off-the-record: no disk cache, no cookies, no personal profile!
    profile.setPersistentCookiesPolicy(QWebEngineProfile.PersistentCookiesPolicy.NoPersistentCookies)
    profile.setHttpCacheType(QWebEngineProfile.HttpCacheType.MemoryHttpCache)
    profile.setHttpCacheMaximumSize(8 * 1024 * 1024)
    page = QWebEnginePage(profile)

    def run_js(script: str, timeout_ms: int = 5000):
        holder = {"done": False, "value": None}
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(timeout_ms)

        def _cb(val):
            holder["done"] = True
            holder["value"] = val
            loop.quit()

        wrapped = f"JSON.stringify((() => {{ return ({script}); }})())"
        page.runJavaScript(wrapped, 0, _cb)
        loop.exec()
        timer.stop()
        if not holder["done"]:
            raise TimeoutError("Sayfa DOM betiği zaman aşımına uğradı.")
        val = holder["value"]
        if isinstance(val, str):
            try:
                return json.loads(val)
            except json.JSONDecodeError:
                return val
        return val

    def navigate(url: str, allow_local_test: bool, timeout_ms: int = 10000) -> dict:
        ok, err = _url_allowed(url, allow_local_test)
        if not ok:
            return {"ok": False, "error": err}
        state = {"finished": False, "ok": False}
        loop = QEventLoop()
        timer = QTimer()
        timer.setSingleShot(True)
        timer.timeout.connect(loop.quit)
        timer.start(timeout_ms)

        def _done(success: bool):
            state["finished"] = True
            state["ok"] = bool(success)
            loop.quit()

        page.loadFinished.connect(_done)
        try:
            page.setUrl(QUrl(url))
            loop.exec()
        finally:
            timer.stop()
            try:
                page.loadFinished.disconnect(_done)
            except RuntimeError:
                pass
        if not state["finished"]:
            page.triggerAction(QWebEnginePage.WebAction.Stop)
            return {"ok": False, "error": "Sayfa yüklemesi zaman aşımına uğradı."}
        if not state["ok"]:
            return {"ok": False, "error": f"Sayfa yüklenemedi: {url}"}
        # Check for CAPTCHA / anti-bot gates
        gate = run_js(
            """(() => {
                const txt = (document.body ? document.body.innerText : '').toLowerCase();
                const hasCaptcha = Boolean(
                    document.querySelector('iframe[src*="recaptcha"], iframe[src*="hcaptcha"], iframe[src*="turnstile"], .g-recaptcha, .h-captcha, .cf-turnstile')
                    || /verify you are human|insan olduğunuzu doğrulayın|captcha/.test(txt)
                );
                return {title: document.title || '', url: location.href, hasCaptcha};
            })()"""
        ) or {}
        if gate.get("hasCaptcha"):
            return {
                "ok": False,
                "blocked_by_captcha": True,
                "error": "Sayfada CAPTCHA / bot koruması tespit edildi; güvenlik politikası gereği aşılmadı. "
                         "Bu yalnız Yaver'in ayrı tarayıcısı: sayfa kullanıcının kendi tarayıcısında açılıyorsa işi orada sürdür.",
            }
        return {"ok": True, "title": str(gate.get("title") or ""), "url": str(gate.get("url") or url)}

    def discover_elements() -> dict:
        items = run_js(
            """(() => {
                const out = [];
                const nodes = document.querySelectorAll('a, button, input, textarea, select, h1, h2, h3, form');
                let idx = 0;
                for (const el of nodes) {
                    if (out.length >= 60) break;
                    const tag = el.tagName.toLowerCase();
                    const type = (el.getAttribute('type') || '').toLowerCase();
                    const id = el.id || '';
                    const name = el.getAttribute('name') || '';
                    const label = (el.getAttribute('aria-label') || el.getAttribute('placeholder') || el.innerText || '').trim().slice(0, 80);
                    const selector = id ? ('#' + CSS.escape(id)) : (name ? (tag + '[name="' + name.replace(/"/g, '') + '"]') : (tag + ':nth-of-type(' + (++idx) + ')'));
                    out.push({tag, type, id, name, label, selector, blocked: type === 'password'});
                }
                return out;
            })()"""
        )
        return {"ok": True, "elements": items if isinstance(items, list) else []}

    def read_content(max_chars: int = 12000) -> dict:
        data = run_js(
            f"""(() => ({{
                title: document.title || '',
                url: location.href || '',
                text: (document.body ? document.body.innerText : '').trim().slice(0, {int(max_chars)})
            }}))()"""
        ) or {}
        return {"ok": True, "title": str(data.get("title") or ""), "url": str(data.get("url") or ""), "text": str(data.get("text") or "")}

    def fill_input(selector: str, value: str) -> dict:
        sel_json = json.dumps(selector)
        val_json = json.dumps(value)
        res = run_js(
            f"""(() => {{
                const el = document.querySelector({sel_json});
                if (!el) return {{ok: false, error: 'Öge bulunamadı'}};
                const tag = el.tagName.toLowerCase();
                const type = (el.getAttribute('type') || '').toLowerCase();
                const hint = ((el.name || '') + ' ' + (el.id || '') + ' ' + (el.getAttribute('autocomplete') || '')).toLowerCase();
                if (type === 'password' || /password|passwd|otp|cvv|card|token|secret/.test(hint)) {{
                    return {{ok: false, error: 'Parola veya hassas kimlik alanlarına otomatik yazılamaz.'}};
                }}
                if (!['input', 'textarea', 'select'].includes(tag)) {{
                    return {{ok: false, error: 'Hedef bir form girdi alanı değil.'}};
                }}
                el.focus();
                el.value = {val_json};
                el.dispatchEvent(new Event('input', {{bubbles: true}}));
                el.dispatchEvent(new Event('change', {{bubbles: true}}));
                return {{ok: true, value: el.value}};
            }})()"""
        )
        return res if isinstance(res, dict) else {"ok": False, "error": "Girdi yazılamadı."}

    def click_element(selector: str) -> dict:
        sel_json = json.dumps(selector)
        res = run_js(
            f"""(() => {{
                const el = document.querySelector({sel_json});
                if (!el) return {{ok: false, error: 'Tıklanacak öge bulunamadı'}};
                const txt = ((el.innerText || '') + ' ' + (el.id || '') + ' ' + (el.className || '')).toLowerCase();
                if (/captcha|recaptcha|turnstile|hcaptcha|verify you are human/.test(txt)) {{
                    return {{ok: false, error: 'CAPTCHA/bot doğrulama ögesine tıklanmaz.'}};
                }}
                el.click();
                return {{ok: true, text: (el.innerText || el.value || '').trim().slice(0, 80)}};
            }})()"""
        )
        # Allow brief DOM update after click
        loop = QEventLoop()
        QTimer.singleShot(150, loop.quit)
        loop.exec()
        return res if isinstance(res, dict) else {"ok": False, "error": "Öge tıklanamadı."}

    # Read commands line by line from stdin
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        req_id = ""
        try:
            req = json.loads(line)
            req_id = str(req.get("id") or "")
            op = str(req.get("op") or "")
            params = req.get("params") or {}
            if op == "close":
                print(json.dumps({"id": req_id, "ok": True}, ensure_ascii=False), flush=True)
                break
            elif op == "navigate":
                out = navigate(
                    str(params.get("url", "")),
                    bool(params.get("allow_local_test", False)),
                    int(params.get("timeout_ms", 10000)),
                )
            elif op == "discover_elements":
                out = discover_elements()
            elif op == "read_content":
                out = read_content(int(params.get("max_chars", 12000)))
            elif op == "fill_input":
                out = fill_input(str(params.get("selector", "")), str(params.get("value", "")))
            elif op == "click_element":
                out = click_element(str(params.get("selector", "")))
            else:
                out = {"ok": False, "error": f"Bilinmeyen tarayıcı işlemi: {op}"}
            out["id"] = req_id
        except Exception as exc:
            out = {"id": req_id, "ok": False, "error": str(exc)[:300]}
        print(json.dumps(out, ensure_ascii=False), flush=True)

    page.deleteLater()
    profile.deleteLater()
    QCoreApplication.processEvents()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
