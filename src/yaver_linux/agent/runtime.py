"""Thin provider-agnostic AgentRuntime contract for Yaver Linux.

Decouples Yaver's UI/Controller and security/tool host layer from the underlying
agent runtime (currently native Codex app-server via dynamicTools + item/tool/call,
with clean extensibility for future officially supported API runtimes).
"""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import hashlib
import json
import re
import time
from typing import Any

from ..security import Mode
from .contracts import ExecutionPlan, RiskLevel


@dataclass(frozen=True)
class RuntimeTurnRequest:
    """Immutable request describing one user turn routed through AgentRuntime."""

    conversation_id: str
    turn_id: str
    user_text: str
    mode: Mode
    workspace_root: str = ""
    model: str = ""
    image_urls: tuple[str, ...] = ()
    developer_context: str = ""
    allow_web_search: bool = True
    allow_hosted_web_search: bool = True
    allow_dynamic_tools: bool = True
    allow_screen_tools: bool = False
    allow_approved_low_medium: bool = False
    reasoning_effort: str = ""
    scope: str = "chat"
    recovery_context: str = ""
    allow_browser_tools: bool = True
    raw_user_query: str = ""
    earlier: tuple[tuple[str, str], ...] = ()  # the last (role, text) of this chat, oldest first
    first_delivery: bool = True  # False: this turn was already sent once (continuation, other provider, failed short cut)
    own_picture: bool = False  # image_urls is the screen Yaver added itself, not something the user attached


def is_browser_tool(capability: str) -> bool:
    return capability.startswith("browser.") or capability == "desktop.open_url"


def is_network_tool(capability: str) -> bool:
    if capability == "browser.open_local_preview":
        return False
    return capability.startswith(("web.", "research.")) or is_browser_tool(capability)


_JUNK_SOURCE_PATH_RE = re.compile(
    r"(?i)(?:^|/)(?:login|signin|sign-in|signup|sign-up|register|auth|oauth|logout|"
    r"cart|sepet|checkout|odeme|account|hesabim|privacy|gizlilik|terms|kullanim-kosullari|"
    r"cookie|cerez|kvkk|unsubscribe|wp-login|cdn-cgi)(?:/|$|\?)"
)
_JUNK_SOURCE_HOSTS = frozenset({
    "doubleclick.net", "googlesyndication.com", "googleadservices.com",
    "googletagmanager.com", "google-analytics.com", "facebook.net",
    "connect.facebook.net", "adservice.google.com", "t.co", "bit.ly",
})


def _is_irrelevant_source_url(url: str, hostname: str) -> bool:
    host = (hostname or "").lower().lstrip("www.")
    if not host or any(host == bad or host.endswith("." + bad) for bad in _JUNK_SOURCE_HOSTS):
        return True
    try:
        from urllib.parse import urlsplit
        path = urlsplit(url).path or ""
    except Exception:
        return False
    if _JUNK_SOURCE_PATH_RE.search(path):
        return True
    return False


_SOURCE_HARVEST_CAPABILITIES = frozenset({
    "research.news_digest",
    "web.read_page",
    "web.read_pages",
    "web.search",
    "web.search_videos",
    "web.inspect_video_transcript",
    "research.package_release_notes",
    "hosted_web_search",
    "browser.navigate",
    "browser.read_content",
    "browser.discover_elements",
    "desktop.open_url",
    "packages.discover_external_sources",
    "packages.discover_sources",
})


def collect_runtime_sources(
    target: list[dict[str, str]], seen: set[str], data: dict[str, Any], capability: str,
) -> bool:
    """Add distinct verified sources, excluding raw extracted webpage hyperlinks and junk links."""
    if str(capability or "").strip() not in _SOURCE_HARVEST_CAPABILITIES:
        return False
    from urllib.parse import urlsplit
    from ..presentation import canonical_source_url
    from ..time_format import source_timestamp

    # NEVER blindly ingest raw webpage `links` extracted by browser.* as citations.
    candidates = []
    for key in ("citations", "sources", "results", "pages", "items", "videos"):
        value = data.get(key)
        if isinstance(value, list):
            candidates.extend(item for item in value if isinstance(item, dict))
        elif isinstance(value, dict) and isinstance(value.get("sample"), list):
            candidates.extend(item for item in value["sample"] if isinstance(item, dict))
    if isinstance(data.get("url"), str) or isinstance(data.get("final_url"), str):
        candidates.append({
            **data,
            "url": str(data.get("final_url") or data.get("url") or "").strip(),
        })
    provenance = {
        "research.news_digest": "publisher_feed",
        "web.read_page": "page_read",
        "web.read_pages": "page_read",
        "web.search": "search_lead",
        "web.search_videos": "video_result",
        "web.inspect_video_transcript": "video_result",
        "research.package_release_notes": "page_read",
        "hosted_web_search": "search_lead",
        "browser.navigate": "browser_page",
        "browser.read_content": "browser_page",
        "browser.discover_elements": "browser_page",
        "desktop.open_url": "visible_browser",
    }.get(capability, "")
    changed = False
    for source in candidates:
        url = str(source.get("url") or source.get("href") or "").strip()
        if not url.startswith(("http://", "https://")) or source.get("ok") is False:
            continue
        try:
            hostname = urlsplit(url).hostname or ""
        except ValueError:
            continue
        if not hostname or _is_irrelevant_source_url(url, hostname):
            continue
        dedup_key = canonical_source_url(url)
        pub_src_val = str(source.get("published_source") or "").strip()[:40]
        row_prov = "publisher_feed" if pub_src_val == "publisher_feed" else provenance
        row = {
            "title": str(source.get("title") or source.get("domain") or url).strip()[:180],
            "url": url,
            "domain": str(source.get("domain") or source.get("host") or hostname).strip()[:120],
            "published": source_timestamp(source.get("published") or source.get("date"))[:60],
            "snippet": str(source.get("snippet") or source.get("summary") or "").strip()[:280],
            "provenance": row_prov,
        }
        if pub_src_val:
            row["published_source"] = pub_src_val
        if source.get("provider"):
            row["provider"] = str(source.get("provider")).strip()[:40]
        for extra_k, extra_lim in (("channel", 90), ("duration", 24), ("thumbnail_url", 260)):
            if source.get(extra_k):
                row[extra_k] = str(source.get(extra_k)).strip()[:extra_lim]
        for stamp in ("modified", "retrieved", "crawled"):
            if source.get(stamp):
                row[stamp] = source_timestamp(source[stamp])[:60]
        if dedup_key in seen or url in seen:
            previous = next(
                (item for item in target if canonical_source_url(item.get("url", "")) == dedup_key or item.get("url") == url),
                None,
            )
            if previous is None:
                continue
            if provenance in ("publisher_feed", "page_read"):
                merged = dict(previous)
                merged.update({k: v for k, v in row.items() if v})
                # Keep an earlier verified provider/search publication date when the fetched page lacks one
                if not row.get("published") and previous.get("published"):
                    merged["published"] = previous["published"]
                    if previous.get("published_source") and not row.get("published_source"):
                        merged["published_source"] = previous["published_source"]
                if merged != previous:
                    previous.update(merged)
                    changed = True
            elif row.get("published") and not previous.get("published"):
                previous["published"] = row["published"]
                if row.get("published_source"):
                    previous["published_source"] = row["published_source"]
                changed = True
        else:
            seen.add(dedup_key)
            seen.add(url)
            target.append(row)
            changed = True
    return changed


def collect_runtime_images(
    target: list[dict[str, Any]],
    seen_urls: set[str],
    seen_source_urls: set[str],
    raw_images: Any,
    *,
    limit: int = 12,
) -> int:
    """Harvest verified turn images with per-image-URL and per-source_url deduplication (max 1 card per source page)."""
    from ..presentation import canonical_source_url

    added = 0
    for im in (raw_images or []):
        if not isinstance(im, dict) or len(target) >= limit:
            continue
        iurl = str(im.get("image_url") or "").strip()
        is_generated = bool(im.get("generated"))
        if not (iurl.startswith("https://") or (iurl.startswith("file://") and is_generated)):
            continue
        if iurl in seen_urls:
            continue
        raw_src = str(im.get("source_url") or "").strip()
        src_key = (
            canonical_source_url(raw_src)
            if (raw_src.startswith(("http://", "https://")) and not is_generated)
            else ""
        )
        if src_key and src_key in seen_source_urls:
            continue
        seen_urls.add(iurl)
        if src_key:
            seen_source_urls.add(src_key)
        target.append(dict(im))
        added += 1
    return added


_SOURCE_STOPWORDS = frozenset({
    "ve", "veya", "ile", "icin", "için", "bir", "bu", "su", "şu", "da", "de", "mi", "mu", "mı", "mü",
    "gibi", "daha", "en", "olan", "olarak", "kadar", "sonra", "once", "önce", "uzerinde", "üzerinde",
    "linux", "yaver", "uygulama", "kur", "kurulum", "arastir", "araştır", "goster", "göster", "hakkinda",
    "hakkında", "the", "and", "for", "with", "from", "that", "this", "http", "https", "www", "com", "org", "net",
})


def filter_turn_sources(
    sources: list[dict[str, str]],
    answer: str,
    query: str,
    records: list[Any] | tuple[Any, ...] = (),
) -> list[dict[str, str]]:
    """Keep only sources actually relevant to the current turn's answer and query.

    Preserves all verified page_read / publisher_feed / browser_page sources and any source
    explicitly mentioned by URL or domain in the answer. Filters out unvisited exploratory
    `search_lead` results that have no lexical connection to the query/answer.
    """
    if not sources:
        return []
    import unicodedata
    from urllib.parse import urlsplit

    def _fold_tokens(text: str) -> set[str]:
        norm = unicodedata.normalize("NFKD", str(text or "").casefold().replace("ı", "i"))
        plain = "".join(c for c in norm if not unicodedata.combining(c))
        toks = set(re.findall(r"[a-z0-9]{3,}", plain))
        return toks - _SOURCE_STOPWORDS

    ans_low = str(answer or "").casefold()
    context_tokens = _fold_tokens(f"{query} {answer}")
    has_direct_sources = any(
        isinstance(s, dict) and s.get("provenance") in ("publisher_feed", "page_read", "browser_page", "video_result")
        for s in sources
    )

    kept: list[dict[str, str]] = []
    for src in sources:
        if not isinstance(src, dict):
            continue
        url = str(src.get("url") or "").strip()
        if not url:
            continue
        prov = str(src.get("provenance") or "").strip()
        host = (urlsplit(url).hostname or "").casefold().removeprefix("www.")
        # Always keep verified read/feed/browser/video sources or URLs/domains explicitly cited in the answer
        if prov in ("publisher_feed", "page_read", "browser_page", "video_result"):
            kept.append(src)
            continue
        if url.casefold() in ans_low or (host and len(host) >= 4 and host in ans_low):
            kept.append(src)
            continue
        # Exploratory search_lead: drop if unrelated to query+answer, especially when direct sources exist
        src_tokens = _fold_tokens(
            f"{src.get('title', '')} {src.get('domain', '')} {src.get('snippet', '')} {urlsplit(url).path}"
        )
        overlap = src_tokens & context_tokens
        if has_direct_sources:
            if len(overlap) >= 2:
                kept.append(src)
        else:
            if overlap or not context_tokens:
                kept.append(src)
    return kept


@dataclass
class PendingToolApproval:
    """Digest-, conversation-, mode-, and turn-bound approval token for one tool call.

    Never auto-replayed; immediately invalidated on mode downgrade, conversation
    switch, cancellation, denial, or TTL expiry.
    """

    approval_id: str
    req_id: Any
    call_id: str
    thread_id: str
    turn_id: str
    conversation_id: str
    capability: str
    title_tr: str
    summary_tr: str
    risk: RiskLevel
    params: dict[str, Any]
    plan: ExecutionPlan
    digest: str
    mode_required: Mode = Mode.ROOT
    created_monotonic: float = field(default_factory=time.monotonic)
    ttl_seconds: float = 120.0
    resolved: bool = False
    persist_details: bool = True
    rule_id: str = ""

    def is_expired(self) -> bool:
        return (time.monotonic() - self.created_monotonic) > self.ttl_seconds


def tool_arguments_digest(arguments: dict[str, Any]) -> str:
    """Identify retries of the same operation without storing its parameters."""
    canonical = json.dumps(arguments, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


# Keys that only say where an operation reads or writes. A retry that changes nothing else is the same
# operation at another location (e.g. after a location policy refused the first attempt).
_LOCATION_KEYS = frozenset({
    "path", "paths", "output", "output_path", "output_pdf", "output_wav", "pdf_path", "destination",
    "target", "target_path", "directory", "dir", "output_dir", "project_dir", "filename", "file_name",
})


def tool_intent_digest(arguments: dict[str, Any]) -> str:
    """Identify the same operation retried at a different location, without storing its parameters."""
    if not isinstance(arguments, dict):
        return ""
    rest = {k: v for k, v in arguments.items() if k not in _LOCATION_KEYS}
    if not rest:
        return ""  # nothing but a location: no evidence that two calls had the same purpose
    return tool_arguments_digest(rest)


@dataclass(frozen=True)
class RuntimeToolRecord:
    """Structured record of one native dynamic tool invocation during a turn."""

    call_id: str
    capability: str
    tool_name: str
    namespace: str
    ok: bool
    summary_tr: str
    elapsed_ms: int = 0
    denied: bool = False
    verified: bool | None = None
    data: dict[str, Any] = field(default_factory=dict)
    arguments_digest: str = ""
    arguments_bytes: int = 0
    # Paths the call reads or writes (display/reconciliation only; never re-executed).
    targets: tuple[str, ...] = ()
    produced_targets: tuple[str, ...] = ()
    # Digest of the arguments without location keys (see tool_intent_digest).
    intent_digest: str = ""
    # Human-readable Turkish agent identity ("" for Ana Ajan, or e.g. "Alt ajan · Araştırmacı").
    agent_name: str = ""


@dataclass
class RuntimeTurnResult:
    """Outcome summary of one AgentRuntime turn."""

    status: str  # completed | interrupted | failed
    text: str = ""
    sources: list[dict[str, str]] = field(default_factory=list)
    tool_calls: list[RuntimeToolRecord] = field(default_factory=list)
    elapsed_ms: int = 0
    error: str = ""


class AgentRuntime(ABC):
    """Minimal abstract interface for Yaver's unified native agent runtime."""

    @property
    @abstractmethod
    def active(self) -> bool:
        """Whether a turn is currently running or awaiting human tool approval."""

    @property
    @abstractmethod
    def supports_native_tools(self) -> bool:
        """Whether the active underlying provider supports native dynamic tool calls."""

    @abstractmethod
    def start_turn(self, request: RuntimeTurnRequest) -> bool:
        """Begin executing a user turn through the runtime."""

    @abstractmethod
    def cancel_turn(self) -> None:
        """Cancel any active turn and immediately revoke all pending tool approvals."""

    @abstractmethod
    def approve_pending(self, approval_id: str = "") -> bool:
        """Authorize and execute the matching pending tool approval once."""

    @abstractmethod
    def reject_pending(self, approval_id: str = "", reason: str = "") -> bool:
        """Deny the pending tool approval and return the denial to the model."""

    def withdraw_pending(self, reason: str) -> int:
        """Drop every waiting action made stale by a newer user instruction; none of them runs."""
        return sum(bool(self.reject_pending(a.approval_id, reason=reason)) for a in list(self.pending_approvals))

    @abstractmethod
    def on_mode_changed(self, mode: Mode) -> None:
        """React to Advice <-> Root changes (immediately revoking pending approvals on downgrade)."""

    @abstractmethod
    def on_conversation_changed(self, conversation_id: str) -> None:
        """React to conversation switch/clear (isolating threads and revoking stale approvals)."""
