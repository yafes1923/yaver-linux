"""Phase 7: Unified Local Search across Conversations, Documents, and Tasks.

Read-only, zero-external-dependency local search engine that queries Yaver Linux's
existing SQLite stores (`memory.sqlite3` / `conversations.sqlite3`, `tasks.sqlite3`,
`task-context.db`, and `knowledge_hub.sqlite3`) without mutating them.

Security & Privacy Invariants:
- Opens existing core SQLite databases strictly in read-only URI mode (`?mode=ro`).
- Deleted conversations or files removed from disk NEVER appear in search results.
- Sensitive/secret files are excluded and returned snippets pass through `mask_secrets()`.
- Document passages carry explicit `untrusted_data: True` and
  `trust_boundary: "untrusted_local_document"` metadata.
- Supports both Turkish diacritic-insensitive (`ç/ğ/ı/İ/ö/ş/ü`) and case-sensitive search,
  date-range filtering, kind filtering, and canonical task-status filtering.
"""
from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sqlite3
from typing import Any

from .db_recovery import connect_readonly
from .knowledge_hub import (
    KnowledgeHub,
    TRUST_BOUNDARY_DOCUMENT,
    UNTRUSTED_SAFETY_NOTICE_TR,
    _concept_neighbors,
    _extract_snippet,
    _locate_match_section,
    _parse_iso_datetime,
    _recency_info,
    extract_query_terms,
    fold_turkish,
    is_excluded_path,
    mask_home_path,
    turkish_light_stem,
    turkish_stem_variants,
)
from .memory_trust import scan_prompt_injection
from .sensitive_text import mask_secrets

VALID_KINDS: frozenset[str] = frozenset({"all", "conversation", "document", "task"})
VALID_TASK_STATUSES: frozenset[str] = frozenset({"completed", "partial", "interrupted", "failed", "pending"})

_KIND_ALIASES: dict[str, str] = {
    "": "all",
    "all": "all",
    "tumu": "all",
    "tümü": "all",
    "hepsi": "all",
    "conversation": "conversation",
    "conversations": "conversation",
    "sohbet": "conversation",
    "sohbetler": "conversation",
    "konusma": "conversation",
    "konuşma": "conversation",
    "document": "document",
    "documents": "document",
    "belge": "document",
    "belgeler": "document",
    "task": "task",
    "tasks": "task",
    "gorev": "task",
    "görev": "task",
    "gorevler": "task",
    "görevler": "task",
}

_STATUS_NORMALIZATION_MAP: dict[str, str] = {
    # completed
    "completed": "completed",
    "complete": "completed",
    "done": "completed",
    "success": "completed",
    "succeeded": "completed",
    "tamamlandi": "completed",
    "basarili": "completed",
    # partial
    "partial": "partial",
    "partially_completed": "partial",
    "partially completed": "partial",
    "kismen tamamlandi": "partial",
    "kismi": "partial",
    # interrupted
    "interrupted": "interrupted",
    "paused": "interrupted",
    "cancelled": "interrupted",
    "canceled": "interrupted",
    "aborted": "interrupted",
    "stopped": "interrupted",
    "rejected": "interrupted",
    "denied": "interrupted",
    "iptal edildi": "interrupted",
    "reddedildi": "interrupted",
    "yarim kaldi": "interrupted",
    "kesildi": "interrupted",
    "duraklatildi": "interrupted",
    # failed
    "failed": "failed",
    "fail": "failed",
    "error": "failed",
    "errored": "failed",
    "basarisiz": "failed",
    "hata": "failed",
    # pending
    "pending": "pending",
    "queued": "pending",
    "running": "pending",
    "active": "pending",
    "in_progress": "pending",
    "in progress": "pending",
    "waiting": "pending",
    "idle": "pending",
    "planlandi": "pending",
    "onay bekliyor": "pending",
    "hazirlaniyor": "pending",
    "calisiyor": "pending",
    "dogrulaniyor": "pending",
    "secim bekliyor": "pending",
    "beklemede": "pending",
}

_STATUS_LABEL_TR: dict[str, str] = {
    "completed": "Tamamlandı",
    "partial": "Kısmen tamamlandı",
    "interrupted": "Yarım kaldı / İptal",
    "failed": "Başarısız",
    "pending": "Beklemede / Devam ediyor",
}

_TOKEN_SPLIT_RE = re.compile(r"[0-9A-Za-zÇĞİÖŞÜçğıöşü_]+")


def normalize_kind(kind: str) -> str:
    cleaned = fold_turkish(str(kind or "all").strip())
    return _KIND_ALIASES.get(cleaned, "all")


def normalize_task_status(raw_status: str) -> str:
    """Map Turkish or English task/checkpoint state strings to canonical task_status values."""
    if not raw_status:
        return ""
    folded = fold_turkish(str(raw_status).strip())
    if folded in _STATUS_NORMALIZATION_MAP:
        return _STATUS_NORMALIZATION_MAP[folded]
    # Substring fallbacks for compound status strings (e.g. "kısmen tamamlandı (uyarılı)")
    if "kismen" in folded or "partial" in folded:
        return "partial"
    if "basarisiz" in folded or "fail" in folded or "hata" in folded or "error" in folded:
        return "failed"
    if "iptal" in folded or "yarim" in folded or "redded" in folded or "pause" in folded or "interrupt" in folded:
        return "interrupted"
    if "tamamlan" in folded or "complet" in folded or "done" in folded or "success" in folded:
        return "completed"
    if any(k in folded for k in ("bekl", "calis", "plan", "hazir", "dogrula", "pend", "run", "queue", "wait")):
        return "pending"
    return ""


def _open_readonly(db_path: Path) -> sqlite3.Connection | None:
    """Open an existing SQLite DB in strict read-only URI mode without creating/mutating files."""
    try:
        if not db_path.is_file() or db_path.is_symlink():
            return None
        conn = connect_readonly(db_path.resolve(), timeout=1.5)
        conn.row_factory = sqlite3.Row
        return conn
    except (OSError, ValueError, sqlite3.Error):
        return None


def _table_exists(conn: sqlite3.Connection, table_name: str) -> bool:
    try:
        row = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name=?",
            (table_name,),
        ).fetchone()
        return row is not None
    except sqlite3.Error:
        return False


def _table_columns(conn: sqlite3.Connection, table_name: str) -> set[str]:
    try:
        return {str(r[1]) for r in conn.execute(f"PRAGMA table_info({table_name})").fetchall()}
    except sqlite3.Error:
        return set()


def _text_matches_query(
    query: str,
    *fields: str,
    case_sensitive: bool = False,
) -> tuple[bool, float]:
    """Match multi-token query against fields with Turkish suffix/stem & lightweight concept tolerance."""
    q = str(query or "").strip()
    if not q:
        return True, 0.5

    combined = "\n".join(str(f or "") for f in fields)
    title_field = str(fields[0] or "") if fields else ""

    if case_sensitive:
        tokens = [t for t in _TOKEN_SPLIT_RE.findall(q) if t]
        if not tokens:
            tokens = [q]
        if not all(tok in combined for tok in tokens):
            return False, 0.0
        score = 1.0
        if q in combined:
            score += 0.5
        if q in title_field:
            score += 0.6
        elif any(tok in title_field for tok in tokens):
            score += 0.3
        return True, score

    q_folded = fold_turkish(q)
    raw_tokens = [fold_turkish(t) for t in _TOKEN_SPLIT_RE.findall(q) if t]
    raw_tokens = [t for t in raw_tokens if t]
    if not raw_tokens:
        raw_tokens = [q_folded]

    combined_folded = fold_turkish(combined)
    title_folded = fold_turkish(title_field)

    # 1. Exact folded substring match for all raw tokens (highest precision)
    if all(tok in combined_folded for tok in raw_tokens):
        score = 1.15
        if q_folded in combined_folded:
            score += 0.5
        if q_folded in title_folded:
            score += 0.6
        elif any(tok in title_folded for tok in raw_tokens):
            score += 0.3
        return True, score

    # 2. Turkish light-stem + stopword-filtered natural query + concept overlap fallback
    _all_toks, content_tokens, _rec = extract_query_terms(q)
    if not content_tokens:
        return False, 0.0

    doc_words = [w for w in _TOKEN_SPLIT_RE.findall(combined_folded) if len(w) >= 2]
    doc_stems: set[str] = set()
    for w in doc_words[:4000]:
        doc_stems.add(w)
        doc_stems.add(turkish_light_stem(w))

    title_words = [w for w in _TOKEN_SPLIT_RE.findall(title_folded) if len(w) >= 2]
    title_stems: set[str] = set()
    for tw in title_words:
        title_stems.add(tw)
        title_stems.add(turkish_light_stem(tw))

    matched_terms = 0
    title_matches = 0
    query_stems: set[str] = set()
    for tok in content_tokens:
        variants = turkish_stem_variants(tok)
        query_stems.update(variants)
        if any(v in doc_stems or (len(v) >= 4 and v in combined_folded) for v in variants):
            matched_terms += 1
            if any(v in title_stems or (len(v) >= 4 and v in title_folded) for v in variants):
                title_matches += 1

    n_terms = len(content_tokens)
    coverage = matched_terms / max(1, n_terms)
    concept_hits = len(_concept_neighbors(query_stems) & doc_stems)

    if matched_terms == 0:
        return False, 0.0
    if n_terms >= 2 and coverage < 0.5 and concept_hits == 0:
        return False, 0.0

    score = (coverage * 1.05) + ((title_matches / max(1, n_terms)) * 0.45) + min(0.3, concept_hits * 0.1)
    return True, round(score, 4)


def _deduplicate_results(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Deduplicate unified search results by canonical target identity and content signature."""
    best_by_key: dict[tuple[Any, ...], dict[str, Any]] = {}
    order_keys: list[tuple[Any, ...]] = []

    def _richness(item: dict[str, Any]) -> tuple[float, int, str]:
        target = item.get("target") if isinstance(item.get("target"), dict) else {}
        src_bonus = 1 if target.get("source") == "knowledge_hub" else 0
        has_loc = 1 if item.get("location_label") else 0
        return (float(item.get("score", 0.0)), src_bonus + has_loc, str(item.get("timestamp", "")))

    for item in items:
        kind = str(item.get("kind") or "")
        target = item.get("target") if isinstance(item.get("target"), dict) else {}
        if kind == "document":
            fp = str(target.get("file_path") or item.get("display_path") or item.get("id") or "")
            try:
                canon_fp = str(Path(fp).expanduser().resolve()) if fp and not fp.startswith("~") else fp
            except OSError:
                canon_fp = fp
            primary_key: tuple[Any, ...] = ("document", canon_fp)
        elif kind == "conversation":
            cid = str(target.get("conversation_id") or item.get("id") or "")
            primary_key = ("conversation", cid)
        elif kind == "task":
            tid = str(target.get("checkpoint_id") or target.get("task_id") or item.get("id") or "")
            primary_key = ("task", tid)
        else:
            primary_key = (kind, str(item.get("id") or ""))

        if primary_key not in best_by_key:
            best_by_key[primary_key] = item
            order_keys.append(primary_key)
        elif _richness(item) > _richness(best_by_key[primary_key]):
            best_by_key[primary_key] = item

    # Secondary content-signature dedup to prevent identical records stored in duplicate DBs
    deduped: list[dict[str, Any]] = []
    seen_content: set[tuple[str, str, str]] = set()
    for key in order_keys:
        item = best_by_key[key]
        sig = (
            str(item.get("kind") or ""),
            fold_turkish(str(item.get("title") or ""))[:90],
            fold_turkish(str(item.get("snippet") or ""))[:140],
        )
        if sig[1] and sig in seen_content:
            continue
        seen_content.add(sig)
        deduped.append(item)
    return deduped


def _in_date_range(
    dt: datetime | None,
    dt_from: datetime | None,
    dt_to: datetime | None,
) -> bool:
    if dt_from is None and dt_to is None:
        return True
    if dt is None:
        return False
    if dt_from is not None and dt < dt_from:
        return False
    if dt_to is not None and dt > dt_to:
        return False
    return True


def _dt_to_iso(dt: datetime | None, fallback: str = "") -> str:
    if dt is not None:
        return dt.astimezone(timezone.utc).isoformat(timespec="seconds")
    return str(fallback or "")


class UnifiedLocalSearch:
    """Fast local unified search across Yaver conversations, indexed/generated documents, and tasks."""

    def __init__(
        self,
        profile_dir: str | Path | None = None,
        *,
        memory_db: str | Path | None = None,
        conversations_db: str | Path | None = None,
        tasks_db: str | Path | None = None,
        task_context_db: str | Path | None = None,
        knowledge_hub_db: str | Path | None = None,
        knowledge_hub: KnowledgeHub | None = None,
    ) -> None:
        self.profile_dir = Path(profile_dir).expanduser() if profile_dir is not None else None
        self.knowledge_hub = knowledge_hub

        # Resolve candidate DB paths cleanly without mutating or creating missing files.
        self._conversation_dbs: list[Path] = []
        if memory_db is not None:
            self._conversation_dbs.append(Path(memory_db).expanduser())
        if conversations_db is not None:
            self._conversation_dbs.append(Path(conversations_db).expanduser())
        if self.profile_dir is not None and not self._conversation_dbs:
            self._conversation_dbs.extend([
                self.profile_dir / "memory.sqlite3",
                self.profile_dir / "conversations.sqlite3",
            ])

        self._tasks_dbs: list[Path] = []
        if tasks_db is not None:
            self._tasks_dbs.append(Path(tasks_db).expanduser())
        elif self.profile_dir is not None:
            self._tasks_dbs.extend([
                self.profile_dir / "actions" / "tasks.sqlite3",
                self.profile_dir / "tasks.sqlite3",
            ])

        self._task_context_dbs: list[Path] = []
        if task_context_db is not None:
            self._task_context_dbs.append(Path(task_context_db).expanduser())
        elif self.profile_dir is not None:
            self._task_context_dbs.extend([
                self.profile_dir / "actions" / "task-context.db",
                self.profile_dir / "task-context.db",
                self.profile_dir / "actions" / "task_context.sqlite3",
                self.profile_dir / "task_context.sqlite3",
            ])

        if knowledge_hub_db is not None:
            self._knowledge_hub_db: Path | None = Path(knowledge_hub_db).expanduser()
        elif knowledge_hub is not None:
            self._knowledge_hub_db = knowledge_hub.db_path
        elif self.profile_dir is not None:
            self._knowledge_hub_db = self.profile_dir / "knowledge_hub.sqlite3"
        else:
            self._knowledge_hub_db = None

    def search(
        self,
        query: str = "",
        *,
        kind: str = "all",
        date_from: str = "",
        date_to: str = "",
        task_status: str = "",
        limit: int = 30,
        case_sensitive: bool = False,
        include_archived: bool = True,
    ) -> list[dict[str, Any]]:
        """Run unified local search and return structured, target-addressable results."""
        norm_kind = normalize_kind(kind)
        norm_status = normalize_task_status(task_status) if str(task_status or "").strip() else ""
        if str(task_status or "").strip() and not norm_status:
            # Explicit unknown task_status returns empty rather than silently ignoring the filter.
            return []

        cap = max(1, min(200, int(limit)))
        dt_from = _parse_iso_datetime(date_from, end_of_day=False)
        dt_to = _parse_iso_datetime(date_to, end_of_day=True)

        # If a specific task_status filter is requested, restrict to tasks even when kind == "all".
        effective_kind = "task" if (norm_status and norm_kind == "all") else norm_kind
        if norm_status and norm_kind != "all" and norm_kind != "task":
            return []

        results: list[dict[str, Any]] = []
        if effective_kind in ("all", "conversation"):
            results.extend(
                self._search_conversations(
                    query,
                    dt_from=dt_from,
                    dt_to=dt_to,
                    limit=cap,
                    case_sensitive=case_sensitive,
                    include_archived=include_archived,
                )
            )
        if effective_kind in ("all", "document"):
            results.extend(
                self._search_documents(
                    query,
                    date_from=date_from,
                    date_to=date_to,
                    dt_from=dt_from,
                    dt_to=dt_to,
                    limit=cap,
                    case_sensitive=case_sensitive,
                )
            )
        if effective_kind in ("all", "task"):
            results.extend(
                self._search_tasks(
                    query,
                    dt_from=dt_from,
                    dt_to=dt_to,
                    task_status=norm_status,
                    limit=cap,
                    case_sensitive=case_sensitive,
                )
            )

        # Deduplicate across stores and sort by relevance score descending, then timestamp descending.
        results = _deduplicate_results(results)
        results.sort(key=lambda item: (float(item.get("score", 0.0)), str(item.get("timestamp", ""))), reverse=True)
        return results[:cap]

    # ---- Conversations ----

    def _search_conversations(
        self,
        query: str,
        *,
        dt_from: datetime | None,
        dt_to: datetime | None,
        limit: int,
        case_sensitive: bool,
        include_archived: bool,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen_conv_ids: set[str] = set()

        for db_path in self._conversation_dbs:
            conn = _open_readonly(db_path)
            if conn is None:
                continue
            try:
                if not _table_exists(conn, "conversations"):
                    continue
                conv_cols = _table_columns(conn, "conversations")
                has_archived = "archived" in conv_cols
                has_deleted_col = "deleted" in conv_cols
                has_messages = _table_exists(conn, "messages")

                # Respect optional deleted_conversations tombstone table if present.
                deleted_ids: set[str] = set()
                if _table_exists(conn, "deleted_conversations"):
                    try:
                        deleted_ids = {
                            str(r[0]) for r in conn.execute("SELECT id FROM deleted_conversations").fetchall()
                        }
                    except sqlite3.Error:
                        deleted_ids = set()

                archived_expr = "c.archived" if has_archived else "0"
                where_parts = ["1=1"]
                if not include_archived and has_archived:
                    where_parts.append("c.archived = 0")
                if has_deleted_col:
                    where_parts.append("c.deleted = 0")

                conv_rows = conn.execute(
                    f"SELECT c.id, c.title, c.updated, {archived_expr} AS archived "
                    f"FROM conversations c WHERE {' AND '.join(where_parts)} "
                    f"ORDER BY c.updated DESC LIMIT 500"
                ).fetchall()

                for conv in conv_rows:
                    cid = str(conv["id"])
                    if cid in seen_conv_ids or cid in deleted_ids:
                        continue
                    title = str(conv["title"] or "Sohbet")
                    updated_str = str(conv["updated"] or "")
                    archived = bool(conv["archived"])
                    conv_dt = _parse_iso_datetime(updated_str)

                    # Search messages linked strictly to this existing conversation (INNER JOIN guarantee).
                    best_hit: dict[str, Any] | None = None
                    if has_messages:
                        msg_rows = conn.execute(
                            """
                            SELECT m.id, m.role, m.text, m.stamp, m.status
                            FROM messages m
                            INNER JOIN conversations c ON c.id = m.conversation
                            WHERE m.conversation = ?
                            ORDER BY m.id DESC
                            LIMIT 250
                            """,
                            (cid,),
                        ).fetchall()
                        for msg in msg_rows:
                            m_text = str(msg["text"] or "")
                            matched, score = _text_matches_query(query, title, m_text, case_sensitive=case_sensitive)
                            if not matched:
                                continue
                            # Messages in MemoryStore may store short HH:MM in `stamp`; fall back to conversation ISO timestamp.
                            m_dt = _parse_iso_datetime(str(msg["stamp"] or "")) or conv_dt
                            if not _in_date_range(m_dt, dt_from, dt_to):
                                continue
                            if best_hit is None or score > best_hit["score"]:
                                best_hit = {
                                    "kind": "conversation",
                                    "kindLabel": "Sohbet",
                                    "id": f"conv:{cid}:{msg['id']}",
                                    "title": mask_secrets(title),
                                    "snippet": _extract_snippet(m_text, query, max_len=240),
                                    "timestamp": _dt_to_iso(m_dt, updated_str),
                                    "score": round(score, 4),
                                    "archived": archived,
                                    "role": str(msg["role"] or ""),
                                    "target": {
                                        "type": "conversation",
                                        "conversation_id": cid,
                                        "message_id": int(msg["id"]),
                                        "archived": archived,
                                    },
                                }
                    # Fall back to matching the conversation title itself if no message matched or no messages table.
                    if best_hit is None:
                        matched, score = _text_matches_query(query, title, case_sensitive=case_sensitive)
                        if matched and _in_date_range(conv_dt, dt_from, dt_to):
                            best_hit = {
                                "kind": "conversation",
                                "kindLabel": "Sohbet",
                                "id": f"conv:{cid}",
                                "title": mask_secrets(title),
                                "snippet": mask_secrets(title),
                                "timestamp": _dt_to_iso(conv_dt, updated_str),
                                "score": round(score, 4),
                                "archived": archived,
                                "role": "",
                                "target": {
                                    "type": "conversation",
                                    "conversation_id": cid,
                                    "message_id": None,
                                    "archived": archived,
                                },
                            }

                    if best_hit is not None:
                        seen_conv_ids.add(cid)
                        out.append(best_hit)
                        if len(out) >= limit * 2:
                            break
            finally:
                conn.close()
        return out

    # ---- Documents (KnowledgeHub + Workspace Artifacts) ----

    def _search_documents(
        self,
        query: str,
        *,
        date_from: str,
        date_to: str,
        dt_from: datetime | None,
        dt_to: datetime | None,
        limit: int,
        case_sensitive: bool,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen_paths: set[str] = set()

        # 1. Indexed documents from KnowledgeHub
        hub_hits: list[dict[str, Any]] = []
        if self.knowledge_hub is not None:
            hub_hits = self.knowledge_hub.search(
                query,
                date_from=date_from,
                date_to=date_to,
                limit=limit * 2,
            )
        elif self._knowledge_hub_db is not None and self._knowledge_hub_db.is_file():
            hub_hits = self._search_knowledge_hub_readonly(
                self._knowledge_hub_db,
                query,
                dt_from=dt_from,
                dt_to=dt_to,
                limit=limit * 2,
                case_sensitive=case_sensitive,
            )

        for hit in hub_hits:
            fp = str(hit["file_path"])
            try:
                canon_fp = str(Path(fp).resolve())
            except OSError:
                canon_fp = fp
            if canon_fp in seen_paths:
                continue
            if case_sensitive and query.strip():
                matched, _ = _text_matches_query(
                    query,
                    str(hit.get("title", "")),
                    str(hit.get("snippet", "")),
                    str(hit.get("file_name", "")),
                    case_sensitive=True,
                )
                if not matched:
                    continue
            seen_paths.add(canon_fp)
            seen_paths.add(fp)
            out.append(
                {
                    "kind": "document",
                    "kindLabel": "Belge",
                    "id": f"doc:{hit.get('doc_id', canon_fp)}",
                    "doc_id": hit.get("doc_id"),
                    "title": mask_secrets(str(hit.get("title") or Path(fp).name)),
                    "snippet": mask_secrets(str(hit.get("snippet") or "")),
                    "display_path": str(hit.get("display_path") or mask_home_path(canon_fp)),
                    "timestamp": str(hit.get("modified_at") or hit.get("indexed_at") or ""),
                    "score": round(float(hit.get("score", 0.8)) + 0.3, 4),
                    "projectName": str(hit.get("project_name") or ""),
                    "tags": list(hit.get("tags") or []),
                    "ext": str(hit.get("ext") or Path(fp).suffix.casefold()),
                    "page_number": hit.get("page_number"),
                    "page_label": str(hit.get("page_label") or ""),
                    "section_title": str(hit.get("section_title") or ""),
                    "location_label": str(hit.get("location_label") or ""),
                    "recency_label_tr": str(hit.get("recency_label_tr") or ""),
                    "is_recent": bool(hit.get("is_recent", False)),
                    "duplicate_count": int(hit.get("duplicate_count") or 1),
                    "duplicate_paths": list(hit.get("duplicate_paths") or []),
                    "trust_boundary": TRUST_BOUNDARY_DOCUMENT,
                    "untrusted_data": True,
                    "injection_detected": bool(hit.get("injection_detected", False)),
                    "injection_warning": str(hit.get("injection_warning") or ""),
                    "safety_notice_tr": UNTRUSTED_SAFETY_NOTICE_TR,
                    "target": {
                        "type": "document",
                        "file_path": canon_fp,
                        "display_path": str(hit.get("display_path") or mask_home_path(canon_fp)),
                        "doc_id": hit.get("doc_id"),
                        "source": "knowledge_hub",
                    },
                }
            )

        # 2. Workspace-produced documents from `task-context.db` (`artifact_registry`)
        for tc_db in self._task_context_dbs:
            conn = _open_readonly(tc_db)
            if conn is None:
                continue
            try:
                if not _table_exists(conn, "artifact_registry"):
                    continue
                rows = conn.execute(
                    """
                    SELECT path, conversation_id, capability, project_dir, summary_tr, updated_at
                    FROM artifact_registry
                    ORDER BY updated_at DESC
                    LIMIT 300
                    """
                ).fetchall()
                for row in rows:
                    fp = str(row["path"] or "").strip()
                    if not fp:
                        continue
                    p = Path(fp)
                    # Deleted, symlinked, or sensitive files MUST NEVER appear.
                    if not p.is_file() or p.is_symlink():
                        continue
                    try:
                        canon_fp = str(p.resolve())
                    except OSError:
                        continue
                    if canon_fp in seen_paths or fp in seen_paths:
                        continue
                    excluded, _ = is_excluded_path(p)
                    if excluded:
                        continue
                    summary = str(row["summary_tr"] or "")
                    proj_dir = str(row["project_dir"] or "")
                    dt = _parse_iso_datetime(row["updated_at"])
                    if not _in_date_range(dt, dt_from, dt_to):
                        continue
                    matched, score = _text_matches_query(
                        query, p.name, summary, proj_dir, case_sensitive=case_sensitive
                    )
                    if not matched:
                        continue

                    # Prompt-injection scan on artifact summary + small text file head (defense-in-depth).
                    sample_text = f"{p.name}\n{summary}"
                    if p.suffix.casefold() in {".md", ".markdown", ".txt", ".rst", ".log", ".json", ".csv", ".html", ".htm"}:
                        try:
                            head_bytes = p.read_bytes()[:4096]
                            if b"\x00" not in head_bytes:
                                sample_text += "\n" + head_bytes.decode("utf-8", errors="ignore")
                        except OSError:
                            pass
                    inj = scan_prompt_injection(sample_text)

                    try:
                        mtime_ns = p.stat().st_mtime_ns
                    except OSError:
                        mtime_ns = 0
                    recency_label, _rb, is_recent = _recency_info(mtime_ns) if mtime_ns else ("", 0.0, False)

                    seen_paths.add(canon_fp)
                    seen_paths.add(fp)
                    masked_path = mask_home_path(canon_fp)
                    out.append(
                        {
                            "kind": "document",
                            "kindLabel": "Belge",
                            "id": f"artifact:{canon_fp}",
                            "doc_id": None,
                            "title": mask_secrets(p.name),
                            "snippet": _extract_snippet(summary or masked_path, query, max_len=240),
                            "display_path": masked_path,
                            "timestamp": _dt_to_iso(dt),
                            "score": round(score, 4),
                            "projectName": Path(proj_dir).name if proj_dir else "",
                            "tags": [],
                            "ext": p.suffix.casefold(),
                            "page_number": None,
                            "page_label": "",
                            "section_title": "",
                            "location_label": "",
                            "recency_label_tr": recency_label,
                            "is_recent": is_recent,
                            "duplicate_count": 1,
                            "duplicate_paths": [],
                            "trust_boundary": TRUST_BOUNDARY_DOCUMENT,
                            "untrusted_data": True,
                            "injection_detected": not inj.is_clean,
                            "injection_warning": inj.summary_tr,
                            "safety_notice_tr": UNTRUSTED_SAFETY_NOTICE_TR,
                            "target": {
                                "type": "document",
                                "file_path": canon_fp,
                                "display_path": masked_path,
                                "doc_id": None,
                                "conversation_id": str(row["conversation_id"] or ""),
                                "source": "artifact_registry",
                            },
                        }
                    )
            finally:
                conn.close()

        return out

    def _search_knowledge_hub_readonly(
        self,
        db_path: Path,
        query: str,
        *,
        dt_from: datetime | None,
        dt_to: datetime | None,
        limit: int,
        case_sensitive: bool,
    ) -> list[dict[str, Any]]:
        conn = _open_readonly(db_path)
        if conn is None:
            return []
        try:
            if not _table_exists(conn, "indexed_documents"):
                return []
            doc_cols = _table_columns(conn, "indexed_documents")
            sec_col = "d.sections_json" if "sections_json" in doc_cols else "'[]' AS sections_json"
            mtime_col = "d.mtime_ns" if "mtime_ns" in doc_cols else "0 AS mtime_ns"
            sha_col = "d.sha256" if "sha256" in doc_cols else "'' AS sha256"
            rows = conn.execute(
                f"""
                SELECT d.id, d.file_path, d.file_name, d.ext, d.title, d.project_name,
                       d.tags_json, d.content_text, d.content_preview, {sec_col},
                       {mtime_col}, {sha_col},
                       d.injection_flagged, d.injection_summary, d.modified_at, d.indexed_at,
                       r.root_path
                FROM indexed_documents d
                JOIN indexed_roots r ON r.id = d.root_id
                ORDER BY d.modified_at DESC
                LIMIT 500
                """
            ).fetchall()
            sha_paths: dict[str, list[str]] = {}
            for r in rows:
                s = str(r["sha256"] or "")
                fp_s = str(r["file_path"])
                if s and Path(fp_s).is_file() and not Path(fp_s).is_symlink():
                    sha_paths.setdefault(s, []).append(fp_s)

            hits: list[dict[str, Any]] = []
            for row in rows:
                fp = str(row["file_path"])
                p = Path(fp)
                if not p.is_file() or p.is_symlink():
                    continue
                excluded, _ = is_excluded_path(p, root_path=Path(str(row["root_path"])))
                if excluded:
                    continue
                dt = _parse_iso_datetime(str(row["modified_at"] or ""))
                if not _in_date_range(dt, dt_from, dt_to):
                    continue
                text_body = str(row["content_text"] or row["content_preview"] or "")
                matched, score = _text_matches_query(
                    query,
                    str(row["title"] or ""),
                    text_body,
                    str(row["file_name"] or ""),
                    str(row["project_name"] or ""),
                    case_sensitive=case_sensitive,
                )
                if not matched:
                    continue
                try:
                    tags = json.loads(row["tags_json"] or "[]")
                except (ValueError, TypeError):
                    tags = []
                try:
                    sections = json.loads(row["sections_json"] or "[]")
                    if not isinstance(sections, list):
                        sections = []
                except (ValueError, TypeError):
                    sections = []
                page_number, page_label, section_title, location_label = _locate_match_section(
                    text_body, sections, query
                )
                mtime_ns = int(row["mtime_ns"] or 0)
                recency_label, _rb, is_recent = _recency_info(mtime_ns) if mtime_ns else ("", 0.0, False)
                sha_s = str(row["sha256"] or "")
                copies = sha_paths.get(sha_s, [fp]) if sha_s else [fp]
                hits.append(
                    {
                        "doc_id": int(row["id"]),
                        "file_path": fp,
                        "display_path": mask_home_path(fp),
                        "file_name": str(row["file_name"]),
                        "ext": str(row["ext"]),
                        "title": str(row["title"]),
                        "project_name": str(row["project_name"]),
                        "tags": tags,
                        "snippet": _extract_snippet(text_body, query, max_len=240),
                        "score": score,
                        "page_number": page_number,
                        "page_label": page_label,
                        "section_title": section_title,
                        "location_label": location_label,
                        "recency_label_tr": recency_label,
                        "is_recent": is_recent,
                        "duplicate_count": max(1, len(copies)),
                        "duplicate_paths": [mask_home_path(c) for c in copies if c != fp],
                        "modified_at": str(row["modified_at"]),
                        "indexed_at": str(row["indexed_at"]),
                        "injection_detected": bool(row["injection_flagged"]),
                        "injection_warning": str(row["injection_summary"] or ""),
                    }
                )
                if len(hits) >= limit:
                    break
            return hits
        finally:
            conn.close()

    # ---- Tasks (tasks.sqlite3 + task-context.db checkpoints) ----

    def _search_tasks(
        self,
        query: str,
        *,
        dt_from: datetime | None,
        dt_to: datetime | None,
        task_status: str,
        limit: int,
        case_sensitive: bool,
    ) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        seen_ids: set[str] = set()

        # 1. TaskStore (`tasks.sqlite3`: `tasks`, optional `automation_tasks` / `automation_runs`)
        for tdb in self._tasks_dbs:
            conn = _open_readonly(tdb)
            if conn is None:
                continue
            try:
                if _table_exists(conn, "tasks"):
                    rows = conn.execute(
                        "SELECT id, stamp, state, metadata, result FROM tasks ORDER BY stamp DESC, rowid DESC LIMIT 300"
                    ).fetchall()
                    for row in rows:
                        tid = str(row["id"])
                        if tid in seen_ids:
                            continue
                        raw_state = str(row["state"] or "")
                        norm_st = normalize_task_status(raw_state)
                        if task_status and norm_st != task_status:
                            continue
                        stamp = str(row["stamp"] or "")
                        dt = _parse_iso_datetime(stamp)
                        if not _in_date_range(dt, dt_from, dt_to):
                            continue
                        try:
                            meta = json.loads(row["metadata"] or "{}")
                        except (ValueError, TypeError):
                            meta = {}
                        if not isinstance(meta, dict):
                            meta = {}
                        title = str(meta.get("title") or meta.get("description") or meta.get("action") or tid)
                        desc = str(meta.get("description") or "")
                        res_text = str(row["result"] or "")
                        action = str(meta.get("action") or "")
                        err_text = str(meta.get("error") or "")

                        matched, score = _text_matches_query(
                            query, title, desc, res_text, action, err_text, raw_state,
                            case_sensitive=case_sensitive,
                        )
                        if not matched:
                            continue
                        seen_ids.add(tid)
                        snippet_src = res_text or desc or err_text or title
                        out.append(
                            {
                                "kind": "task",
                                "kindLabel": "Görev",
                                "id": f"task:{tid}",
                                "title": mask_secrets(title)[:160],
                                "snippet": _extract_snippet(snippet_src, query, max_len=240),
                                "timestamp": _dt_to_iso(dt, stamp),
                                "score": round(score, 4),
                                "status": norm_st or "pending",
                                "statusLabel": raw_state or _STATUS_LABEL_TR.get(norm_st, "Görev"),
                                "action": action,
                                "target": {
                                    "type": "task",
                                    "task_id": tid,
                                    "checkpoint_id": None,
                                    "conversation_id": str(meta.get("conversation_id") or ""),
                                    "status": norm_st or "pending",
                                },
                            }
                        )
                        if len(out) >= limit * 2:
                            break

                # Optional scheduled automation tasks in `tasks.sqlite3`
                if _table_exists(conn, "automation_tasks"):
                    acols = _table_columns(conn, "automation_tasks")
                    if {"id", "name", "prompt"}.issubset(acols):
                        status_col = "last_status" if "last_status" in acols else ("status" if "status" in acols else "''")
                        ts_col = "updated_at" if "updated_at" in acols else ("created_at" if "created_at" in acols else "''")
                        rows = conn.execute(
                            f"SELECT id, name, prompt, {status_col} AS st, {ts_col} AS ts FROM automation_tasks LIMIT 200"
                        ).fetchall()
                        for row in rows:
                            aid = f"auto:{row['id']}"
                            if aid in seen_ids:
                                continue
                            raw_st = str(row["st"] or "pending")
                            norm_st = normalize_task_status(raw_st) or "pending"
                            if task_status and norm_st != task_status:
                                continue
                            dt = _parse_iso_datetime(row["ts"])
                            if not _in_date_range(dt, dt_from, dt_to):
                                continue
                            name = str(row["name"] or aid)
                            prompt = str(row["prompt"] or "")
                            matched, score = _text_matches_query(
                                query, name, prompt, raw_st, case_sensitive=case_sensitive
                            )
                            if not matched:
                                continue
                            seen_ids.add(aid)
                            out.append(
                                {
                                    "kind": "task",
                                    "kindLabel": "Görev",
                                    "id": aid,
                                    "title": mask_secrets(name)[:160],
                                    "snippet": _extract_snippet(prompt or name, query, max_len=240),
                                    "timestamp": _dt_to_iso(dt, str(row["ts"] or "")),
                                    "score": round(score, 4),
                                    "status": norm_st,
                                    "statusLabel": _STATUS_LABEL_TR.get(norm_st, raw_st),
                                    "action": "automation.task",
                                    "target": {
                                        "type": "task",
                                        "task_id": str(row["id"]),
                                        "checkpoint_id": None,
                                        "conversation_id": "",
                                        "status": norm_st,
                                    },
                                }
                            )
            finally:
                conn.close()

        # 2. TaskContextStore checkpoints (`task-context.db` -> `task_checkpoints`)
        for tc_db in self._task_context_dbs:
            conn = _open_readonly(tc_db)
            if conn is None:
                continue
            try:
                if _table_exists(conn, "task_checkpoints"):
                    rows = conn.execute(
                        """
                        SELECT checkpoint_id, conversation_id, task_id, status,
                               interruption_reason, created_at, updated_at, payload_json
                        FROM task_checkpoints
                        ORDER BY updated_at DESC
                        LIMIT 300
                        """
                    ).fetchall()
                    for row in rows:
                        cp_id = str(row["checkpoint_id"])
                        key = f"cp:{cp_id}"
                        if key in seen_ids:
                            continue
                        raw_st = str(row["status"] or "")
                        norm_st = normalize_task_status(raw_st) or "interrupted"
                        if task_status and norm_st != task_status:
                            continue
                        dt = _parse_iso_datetime(row["updated_at"]) or _parse_iso_datetime(row["created_at"])
                        if not _in_date_range(dt, dt_from, dt_to):
                            continue
                        try:
                            payload = json.loads(row["payload_json"] or "{}")
                        except (ValueError, TypeError):
                            payload = {}
                        if not isinstance(payload, dict):
                            payload = {}
                        goal = str(
                            payload.get("goal")
                            or payload.get("original_request")
                            or payload.get("title")
                            or payload.get("summary_tr")
                            or f"Kontrol noktası {cp_id}"
                        )
                        reason = str(row["interruption_reason"] or "")
                        summary = str(payload.get("summary_tr") or payload.get("next_step") or reason or goal)
                        matched, score = _text_matches_query(
                            query, goal, summary, reason, str(row["task_id"] or ""),
                            case_sensitive=case_sensitive,
                        )
                        if not matched:
                            continue
                        seen_ids.add(key)
                        out.append(
                            {
                                "kind": "task",
                                "kindLabel": "Görev",
                                "id": key,
                                "title": mask_secrets(goal)[:160],
                                "snippet": _extract_snippet(summary, query, max_len=240),
                                "timestamp": _dt_to_iso(dt),
                                "score": round(score, 4),
                                "status": norm_st,
                                "statusLabel": _STATUS_LABEL_TR.get(norm_st, raw_st),
                                "action": "task.checkpoint",
                                "target": {
                                    "type": "task",
                                    "task_id": str(row["task_id"] or ""),
                                    "checkpoint_id": cp_id,
                                    "conversation_id": str(row["conversation_id"] or ""),
                                    "status": norm_st,
                                },
                            }
                        )
                        if len(out) >= limit * 2:
                            break
            finally:
                conn.close()

        return out
