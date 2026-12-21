"""Security coverage for packages the Arch tracker does not know (CachyOS, vendor and git packages).

Every source here has to earn trust: an empty answer counts only when the same source also answers
correctly for a known-vulnerable version, or already holds records for that very project. Anything that
cannot be decided stays "unverified"; it is never shown as safe.

The full kernel query takes minutes, so it runs in the background once a day or when an installed
version changes. Guardian scans only read the stored result.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import time
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any, Callable

SCHEMA = 2
CHECKER_VERSION = 2
FILE_NAME = "package-coverage.json"
REFRESH_S = 24 * 3600
RETRY_S = 3600
KEEP_S = 7 * 24 * 3600
_HOSTS = frozenset({"api.osv.dev", "api.github.com", "www.kernel.org"})
_MAX_BYTES = 8 * 1024 * 1024
_KERNEL_RE = re.compile(r"^linux-cachyos(?!.*-headers$)(?:-[a-z0-9-]+)?$")
_KERNEL_CONTROL = "6.1.1"  # first 6.1 stable release; has thousands of kernel.org CVE records
_CODE_SUFFIXES = (".sh", ".bash", ".zsh", ".fish", ".py", ".js", ".mjs", ".qml", ".lua", ".pl", ".rb",
                  ".service", ".hook", ".so", ".ko", ".ko.zst", ".ko.xz", ".jar", ".wasm")


class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl)[:2] != urllib.parse.urlsplit(req.full_url)[:2]:
            raise ValueError("Güvenlik kaynağı başka bir sunucuya yönlendirdi; reddedildi.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def fetch_json(url: str, body: Any = None, *, timeout_s: float = 60.0) -> Any:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in _HOSTS or parts.username or parts.password:
        raise ValueError("İzin verilmeyen güvenlik kaynağı.")
    headers = {"User-Agent": "YaverLinux-Guardian/1.0 (+local-security-feeds)", "Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.build_opener(_SameHostRedirect()).open(request, timeout=timeout_s) as resp:
        raw = resp.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("Güvenlik kaynağı yanıtı beklenenden büyük.")
    return json.loads(raw.decode("utf-8"))


# ---- installed package facts ----

def package_facts(name: str) -> dict[str, Any]:
    """Upstream repository and whether the package ships anything that can run."""
    env = {**os.environ, "LC_ALL": "C"}
    info = subprocess.run(["pacman", "-Qi", name], capture_output=True, text=True, timeout=10, env=env, check=False).stdout
    match = re.search(r"^URL\s*:\s*https://github\.com/([\w.-]+)/([\w.-]+)", info, re.M)
    repo = f"{match[1]}/{match[2].removesuffix('.git')}" if match else ""
    signed = bool(re.search(r"^Validated By\s*:.*Signature", info, re.M))
    files = subprocess.run(["pacman", "-Qlq", name], capture_output=True, text=True, timeout=20, check=False).stdout
    has_code = not files.strip()  # no file list: do not call it harmless
    for path in files.splitlines():
        if path.endswith("/") or os.path.islink(path):
            continue
        if path.lower().endswith(_CODE_SUFFIXES):
            has_code = True
            break
        try:
            with open(path, "rb") as fh:
                head = fh.read(4)
        except IsADirectoryError:
            continue
        except OSError:
            has_code = True  # unreadable: unknown, so not "data only"
            break
        if head == b"\x7fELF" or head[:2] == b"#!":
            has_code = True
            break
    return {"repo": repo, "signed": signed, "has_code": has_code}


# ---- decisions ----

def _numbers(version: str) -> tuple[int, ...] | None:
    base = version.split(":", 1)[-1].rsplit("-", 1)[0].lstrip("v")
    return tuple(int(x) for x in base.split(".")) if re.fullmatch(r"\d+(?:\.\d+)*", base) else None


def _pad(a: tuple[int, ...], b: tuple[int, ...]) -> tuple[tuple[int, ...], tuple[int, ...]]:
    size = max(len(a), len(b))
    return a + (0,) * (size - len(a)), b + (0,) * (size - len(b))


def in_version_range(version: str, expression: str) -> bool | None:
    """GitHub advisory range such as ">= 1.0, < 1.4". None when either side is not a plain version."""
    mine = _numbers(version)
    clauses = [c.strip() for c in expression.split(",") if c.strip()]
    if mine is None or not clauses:
        return None
    for clause in clauses:
        match = re.fullmatch(r"(<=|>=|<|>|=)\s*v?(\d+(?:\.\d+)*)", clause)
        if not match:
            return None
        left, right = _pad(mine, tuple(int(x) for x in match[2].split(".")))
        if not {"<=": left <= right, ">=": left >= right, "<": left < right, ">": left > right, "=": left == right}[match[1]]:
            return False
    return True


def _git_ref(version: str) -> tuple[str, bool]:
    """(ref, is_commit): CachyOS git packages carry the commit in the version, releases carry a tag."""
    base = version.split(":", 1)[-1].rsplit("-", 1)[0]
    match = re.fullmatch(r"r\d+\.([0-9a-f]{7,40})", base)
    return (match[1], True) if match else (base, False)


class _Repo:
    def __init__(self, repo: str, version: str, fetch: Callable[..., Any]) -> None:
        self.repo, self.version, self.fetch = repo, version, fetch
        self.ref, self.is_commit = _git_ref(version)
        self._resolved: dict[str, Any] | None = None

    def commit(self) -> dict[str, Any]:
        if self._resolved is None:
            tries = [self.ref] if self.is_commit else [f"v{self.ref}", self.ref]
            for n, ref in enumerate(tries):
                try:
                    self._resolved = self.fetch(
                        f"https://api.github.com/repos/{self.repo}/commits/{urllib.parse.quote(ref, safe='')}")
                    break
                except urllib.error.HTTPError as exc:
                    if exc.code not in (404, 422) or n == len(tries) - 1:
                        raise
        return self._resolved or {}

    def relation(self, commit: str) -> str:
        """Position of the installed commit relative to ``commit``: ahead, identical, behind or diverged."""
        if not re.fullmatch(r"[0-9a-f]{7,40}", commit):
            return ""
        data = self.fetch(f"https://api.github.com/repos/{self.repo}/compare/{commit}...{self.commit()['sha']}")
        return str(data.get("status") or "")

    def osv_affected(self, record: dict[str, Any]) -> bool | None:
        needle = f"github.com/{self.repo}".casefold()
        decided: bool | None = None
        for affected in record.get("affected") or ():
            for rng in affected.get("ranges") or ():
                if rng.get("type") != "GIT" or needle not in str(rng.get("repo") or "").casefold():
                    continue
                events = [e for e in rng.get("events") or () if isinstance(e, dict)]
                fixed = [str(e["fixed"]) for e in events if e.get("fixed")]
                last = [str(e["last_affected"]) for e in events if e.get("last_affected")]
                if fixed:
                    states = {self.relation(c) for c in fixed}
                    if states & {"ahead", "identical"}:
                        decided = decided or False
                        continue
                    if states == {"behind"}:
                        return True
                    return None
                if last:
                    states = {self.relation(c) for c in last}
                    if states == {"ahead"}:
                        decided = decided or False
                        continue
                    if states & {"behind", "identical"}:
                        return True
                    return None
                return None  # no end recorded: the record cannot clear this version
        return decided

    def advisory_affected(self, advisory: dict[str, Any]) -> bool | None:
        rows = [v for v in advisory.get("vulnerabilities") or () if isinstance(v, dict)]
        answers = []
        for row in rows:
            patched = str(row.get("patched_versions") or "").strip()
            answer = None if self.is_commit else in_version_range(self.version, str(row.get("vulnerable_version_range") or ""))
            if answer is None and re.fullmatch(r"\d{4}-\d\d-\d\d", patched):
                stamp = str(((self.commit().get("commit") or {}).get("committer") or {}).get("date") or "")[:10]
                # Same day is ambiguous, so only a later commit clears it.
                answer = False if stamp > patched else None
            answers.append(answer)
        if any(a is True for a in answers):
            return True
        return False if answers and all(a is False for a in answers) else None


def check_repo(repo: str, version: str, fetch: Callable[..., Any]) -> dict[str, Any]:
    osv = fetch("https://api.osv.dev/v1/query", {"package": {"name": f"github.com/{repo}", "ecosystem": "GIT"}})
    records = [v for v in osv.get("vulns") or () if isinstance(v, dict)]
    advisories = fetch(f"https://api.github.com/repos/{repo}/security-advisories?per_page=100")
    known = {str(i) for v in records for i in (v.get("id"), *(v.get("aliases") or ()))}
    extra = [a for a in advisories if isinstance(a, dict)
             and not ({str(a.get("cve_id")), str(a.get("ghsa_id"))} & known)]
    if not records and not extra:
        return {"status": "advisories_only", "open": [],
                "reason_tr": "Üreticinin güvenlik duyurularında kayıt yok; bağımsız bir güvenlik veritabanı bu paketi izlemiyor."}
    target = _Repo(repo, version, fetch)
    open_ids, unsure = [], []
    for ident, answer in [*((str(v.get("id")), target.osv_affected(v)) for v in records),
                          *((str(a.get("cve_id") or a.get("ghsa_id")), target.advisory_affected(a)) for a in extra)]:
        if answer:
            open_ids.append(ident)
        elif answer is None:
            unsure.append(ident)
    total = len(records) + len(extra)
    if open_ids:
        return {"status": "affected", "open": open_ids, "reason_tr": f"{total} kayıttan {len(open_ids)} tanesi kurulu sürümü etkiliyor."}
    if unsure:
        return {"status": "unverified", "open": [],
                "reason_tr": f"{total} kayıttan {len(unsure)} tanesinin kurulu sürümü etkileyip etkilemediği belirlenemedi ({', '.join(unsure[:3])})."}
    return {"status": "audited", "open": [], "reason_tr": f"Bilinen {total} kaydın tamamının düzeltmesi kurulu sürümde var."}


def _kernel_records(versions: list[str], fetch: Callable[..., Any]) -> dict[str, set[str]]:
    """Complete kernel.org CVE id sets per version. Raises when a page is missing: a partial list is not an answer."""
    found: dict[str, set[str]] = {v: set() for v in versions}
    pending: dict[str, str] = dict.fromkeys(versions, "")
    for _ in range(40):
        if not pending:
            return found
        order = list(pending)
        reply = fetch("https://api.osv.dev/v1/querybatch", {"queries": [
            {"version": v, "package": {"name": "Kernel", "ecosystem": "Linux"},
             **({"page_token": pending[v]} if pending[v] else {})} for v in order]})
        results = reply.get("results") or []
        if len(results) != len(order):
            raise ValueError("Çekirdek güvenlik kaydı eksik geldi.")
        for version, row in zip(order, results):
            found[version].update(str(x["id"]) for x in (row or {}).get("vulns") or ())
            token = str((row or {}).get("next_page_token") or "")
            if version == _KERNEL_CONTROL or not token:  # the control only has to answer
                pending.pop(version)
            else:
                pending[version] = token
    raise ValueError("Çekirdek güvenlik kaydı tamamlanamadı.")


def check_kernels(kernels: dict[str, str], fetch: Callable[..., Any]) -> dict[str, dict[str, Any]]:
    base = {name: ver.split("-", 1)[0] for name, ver in kernels.items()}
    plain = {n: v for n, v in base.items() if re.fullmatch(r"\d+\.\d+(?:\.\d+)?", v)}
    out = {n: {"status": "unverified", "open": [], "reason_tr": "Deneme çekirdeği sürümü güvenlik kayıtlarıyla eşleştirilemiyor."}
           for n in base if n not in plain}
    if not plain:
        return out
    latest: dict[str, tuple[str, bool]] = {}
    for row in fetch("https://www.kernel.org/releases.json").get("releases") or ():
        if row.get("moniker") in ("stable", "longterm"):
            version = str(row.get("version") or "")
            latest[".".join(version.split(".")[:2])] = (version, bool(row.get("iseol")))
    branch = {n: latest.get(".".join(v.split(".")[:2]), ("", True)) for n, v in plain.items()}
    wanted = sorted({*plain.values(), *(v for v, _eol in branch.values() if v)})
    records = _kernel_records([_KERNEL_CONTROL, *(w for w in wanted if w != _KERNEL_CONTROL)], fetch)
    if not records[_KERNEL_CONTROL]:
        raise ValueError("Çekirdek güvenlik kaynağı bilinen açık sürümü tanımadı; boş sonuç kabul edilmedi.")
    for name, version in plain.items():
        newest, eol = branch[name]
        opened = records[version]
        fixable = sorted(opened - records[newest], reverse=True) if newest and newest != version else []
        waiting = len(opened) - len(fixable)
        reason = f"kernel.org kayıtlarında {version} için {len(opened)} açık kayıt var." if opened else f"kernel.org kayıtlarında {version} için açık kayıt yok."
        if fixable:
            reason += f" {len(fixable)} tanesi {newest} sürümünde düzeltildi."
        if waiting:
            reason += f" {waiting} tanesi için bu dalda henüz düzeltme yok."
        if eol:
            reason += " Bu çekirdek dalı artık desteklenmiyor."
        reason += " CachyOS'un kendi yamaları ayrıca denetlenemez."
        out[name] = {"status": "affected" if opened else "audited", "open": sorted(opened, reverse=True),
                     "fixable": fixable, "fixed_version": newest if fixable else "", "eol": eol, "reason_tr": reason}
    return out


# ---- refresh and storage ----

def load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict) or not isinstance(data.get("packages"), dict):
        return {}
    try:
        schema_v = int(data.get("schema") or 0)
        checker_v = int(data.get("checker_version") or 0)
    except (TypeError, ValueError):
        return {}
    return data if (schema_v == SCHEMA and checker_v >= CHECKER_VERSION) else {}


def is_due(path: Path, installed: dict[str, str], now: float | None = None) -> bool:
    now = time.time() if now is None else now
    data = load(path)
    if not data:
        return True
    pkgs = data["packages"]
    for name in installed:
        row = pkgs.get(name)
        if not isinstance(row, dict):
            continue
        try:
            row_cv = int(row.get("checker_version") or 0)
        except (TypeError, ValueError):
            row_cv = 0
        if row_cv < CHECKER_VERSION:
            return True
    since_try = now - float(data.get("attempted_at") or 0)
    versions_changed = {n: p.get("version") for n, p in pkgs.items()} != installed
    # Paket sürümü değiştiyse 1 saatlik RETRY_S bekleme; yalnız 60 sn koruma süresi uygula.
    if versions_changed:
        return not (0 <= since_try < 60)
    if 0 <= since_try < RETRY_S:
        return False
    return bool(data.get("failed")) or not 0 <= now - float(data.get("checked_at") or 0) < REFRESH_S


def refresh(path: Path, installed: dict[str, str], *, fetch: Callable[..., Any] = fetch_json,
            facts: Callable[[str], dict[str, Any]] = package_facts,
            brave: Callable[[], dict[str, Any]] | None = None, now: float | None = None) -> dict[str, Any]:
    """Audit ``installed`` (packages unknown to the Arch tracker) and store the result atomically."""
    now = time.time() if now is None else now
    stored = load(path)
    old = stored.get("packages") or {}
    retry = set(stored.get("failed") or ())
    # A retry after an outage must not spend the hourly GitHub allowance on packages that already answered.
    fresh = {n: {k: v for k, v in old[n].items() if k != "version"} for n, v in installed.items()
             if n in old and n not in retry and old[n].get("version") == v
             and int(old[n].get("checker_version") or 0) >= CHECKER_VERSION
             and 0 <= now - float(old[n].get("checked_at") or 0) < REFRESH_S - RETRY_S}
    rows: dict[str, dict[str, Any]] = {}
    failed: list[str] = []

    def settle(name: str, work: Callable[[], dict[str, Any]]) -> dict[str, Any]:
        try:
            return {**work(), "checked_at": now}
        except Exception as exc:
            failed.append(name)
            before = old.get(name) or {}
            if before.get("version") == installed[name] and before.get("status") not in (None, "unverified") \
                    and now - float(before.get("checked_at") or 0) < KEEP_S:
                return {k: v for k, v in before.items() if k != "version"}
            return {"status": "unverified", "open": [], "checked_at": now,
                    "reason_tr": ("Güvenlik kaynağının saatlik sorgu sınırı doldu; kendiliğinden yeniden denenecek."
                                  if getattr(exc, "code", 0) in (403, 429) else
                                  "Güvenlik kaynağına ulaşılamadı; kendiliğinden yeniden denenecek.")}

    kernels = {n: v for n, v in installed.items() if _KERNEL_RE.match(n)}
    if kernels and not kernels.keys() <= fresh.keys():
        try:
            checked = check_kernels(kernels, fetch)
        except Exception as exc:
            error = exc

            def fail() -> dict[str, Any]:
                raise error
            checked = {n: settle(n, fail) for n in kernels}
        for name, row in checked.items():
            rows[name] = {"checked_at": now, **row}

    def one(name: str) -> dict[str, Any]:
        if name in fresh:
            return fresh[name]
        if name.endswith("-headers") and name.removesuffix("-headers") in kernels:
            parent = name.removesuffix("-headers")
            same = installed[parent] == installed[name]
            return {"status": rows[parent]["status"] if same and rows[parent]["status"] == "unverified" else
                    "covered_by" if same else "unverified", "open": [], "checked_at": now,
                    "reason_tr": f"Çalışan çekirdek kodu içermez; `{parent}` ile birlikte denetlenir." if same
                    else f"`{parent}` ile sürümü farklı; eşleştirilemedi."}
        if name == "brave-bin" and brave is not None:
            return settle(name, brave)
        before = old.get(name) or {}
        known = before.get("facts") if before.get("version") == installed[name] else None
        about = known if isinstance(known, dict) else facts(name)
        if not about.get("has_code") and about.get("signed"):
            return {"status": "data_only", "open": [], "checked_at": now, "facts": about,
                    "reason_tr": "Yalnız tema, ayar veya liste dosyası içerir; çalışan kod yok ve paket imzası doğrulandı."}
        if not about.get("repo"):
            return {"status": "unverified", "open": [], "checked_at": now, "facts": about,
                    "reason_tr": "Bu paketi izleyen güvenilir bir güvenlik kaynağı bulunamadı."}
        return {**settle(name, lambda: check_repo(about["repo"], installed[name], fetch)), "facts": about}

    rows.update({n: fresh[n] for n in kernels if n not in rows})
    rest = [n for n in installed if n not in rows]
    with ThreadPoolExecutor(max_workers=3, thread_name_prefix="yaver-paket") as pool:
        rows.update(zip(rest, pool.map(one, rest)))
    packages_out: dict[str, dict[str, Any]] = {}
    for n in sorted(installed):
        merged = {"version": installed[n], "checker_version": CHECKER_VERSION, **rows[n]}
        v_status, v_label = row_verification_status(merged, n)
        merged["verification_status"] = v_status
        merged["verification_label_tr"] = v_label
        packages_out[n] = merged
    data = {"schema": SCHEMA, "checker_version": CHECKER_VERSION, "attempted_at": now, "checked_at": now,
            "failed": sorted(failed),
            "packages": packages_out}
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)
    os.replace(temp, path)
    return data


STATUS_TR = {
    "audited": "Denetlendi", "affected": "Açık kayıt var", "covered_by": "Çekirdekle denetlenir",
    "data_only": "Çalışan kod yok", "advisories_only": "Kısmen denetlendi",
    "needs_review": "İnceleme gerekiyor", "unverified": "Doğrulanamadı",
}
VERIFICATION_STATUS_TR = {
    "verified_affected": "Doğrulanmış açık",
    "potential_match": "Olası eşleşme",
    "unaffected": "Etkilenmiyor",
    "fixed": "Düzeltildi",
    "unverified": "Doğrulanamadı",
}
# Only these leave a real blind spot. "advisories_only" and "needs_review" stay here: doubt is not proof of safety.
GAP_STATUSES = frozenset({"advisories_only", "needs_review", "unverified"})


def row_verification_status(row: dict[str, Any], name: str = "") -> tuple[str, str]:
    """Map a package-coverage row to one of the 5 explicit verification statuses."""
    explicit = str((row or {}).get("verification_status") or "").strip().casefold()
    if explicit in VERIFICATION_STATUS_TR:
        return explicit, VERIFICATION_STATUS_TR[explicit]
    status = str((row or {}).get("status") or "").strip().casefold()
    if status == "fixed":
        return "fixed", VERIFICATION_STATUS_TR["fixed"]
    if status == "affected":
        if str(name or "").strip().casefold() == "brave-bin":
            return "potential_match", VERIFICATION_STATUS_TR["potential_match"]
        return "verified_affected", VERIFICATION_STATUS_TR["verified_affected"]
    if status == "needs_review":
        return "potential_match", VERIFICATION_STATUS_TR["potential_match"]
    if status in ("audited", "data_only", "covered_by"):
        return "unaffected", VERIFICATION_STATUS_TR["unaffected"]
    return "unverified", VERIFICATION_STATUS_TR["unverified"]


def current_rows(path: Path, installed: dict[str, str], now: float | None = None) -> dict[str, dict[str, Any]]:
    """Stored rows that still describe the installed versions; old or mismatching ones become unverified."""
    now = time.time() if now is None else now
    stored = load(path).get("packages") or {}
    rows = {}
    for name, version in installed.items():
        row = stored.get(name)
        if (
            not isinstance(row, dict)
            or row.get("version") != version
            or row.get("status") not in STATUS_TR
            or int(row.get("checker_version") or 0) < CHECKER_VERSION
        ):
            row = {"status": "unverified", "open": [], "reason_tr": "Bu sürüm henüz denetlenmedi; arka planda denetlenecek."}
        elif not 0 <= now - float(row.get("checked_at") or 0) < KEEP_S and row["status"] != "data_only":
            row = {"status": "unverified", "open": row.get("open") or [], "reason_tr": "Son denetim bir haftadan eski; sonuç artık geçerli sayılmaz."}
        merged = {**row, "version": version}
        v_status, v_label = row_verification_status(merged, name)
        merged["verification_status"] = v_status
        merged["verification_label_tr"] = v_label
        rows[name] = merged
    return rows
