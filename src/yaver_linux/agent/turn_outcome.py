"""Turn-end reconciliation: decide a turn's real outcome from its tool records.

The task outcome is judged by the final state of each effect, not by the status of every
intermediate call:

* A state-changing call whose result was independently verified is resolved.
* An unverified call is resolved by later evidence in the same family of work: a successful
  read-only observation (screen/window read for UI input, a file read/listing for file
  writes) or a later verified change. The frame in an input's own answer counts only for scrolling, which is
  reading; after a click it shows that the click was sent, not that the requested result was reached.
* A failed attempt (refused, not executed, errored) is superseded when a later verified change
  reached the same goal: the same capability succeeded on retry, or another route produced the
  same output at the same path, or the same operation (identical arguments apart from its location)
  succeeded at another location. Transient UI input (click, key, scroll) is
  superseded by later UI progress followed by a fresh observation. A success on an unrelated
  target never hides a failure.
* A call the owner rejected, or whose approval expired, never ran: it is "declined", not a
  technical failure.
* When every executed call failed, the turn failed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import os
import re
from typing import Any, Callable, Iterable

from .runtime import RuntimeToolRecord

# Transient UI input: a successful attempt is reconciled by any later progress or observation.
_TRANSIENT_INPUT = frozenset({
    "desktop.click", "desktop.double_click", "desktop.press_key", "desktop.scroll", "desktop.type_text",
    "desktop.activate_window", "desktop.focus_app", "desktop.set_window_state", "desktop.open_url",
    "browser.navigate", "browser.click_element", "desktop.set_value", "desktop.drag", "desktop.hover", "desktop.perform_action",
    "desktop.open_path", "desktop.launch_app",
})

# Read-only "ui" tools that never look at the screen, and families that cannot know what an input did there.
_BLIND_UI_READS = frozenset({
    "desktop.screen_share_status", "desktop.backend_status", "desktop.doctor", "desktop.discover_apps",
    "desktop.request_control_permission", "desktop.ocr_image",
})
_REMOTE_FAMILIES = frozenset({"web", "research", "weather", "memory", "task", "tasks"})

_FAMILY_BY_PREFIX = {
    "files": "file", "office": "file", "archive": "file", "documents": "file",
    "desktop": "ui", "interaction": "ui", "browser": "ui", "video": "ui",
}
_FILE_REMOVALS = frozenset({"files.trash", "files.trash_batch"})
_APP_CLOSES = frozenset({"desktop.close_app"})
_IMAGE_UPLOADS = frozenset({"browser.upload_file", "desktop.file_dialog_select"})


_SCRIPT_CHECK = "system.verify_python_script"
_FILE_WRITERS = frozenset({
    "office.create_document", "office.export_pdf", "office.create_spreadsheet", "office.create_presentation", "convert.files",
    "documents.combine_pdf", "video.tts_export", "video.render_motion_graphic", "video.render_timeline"})


_OUTPUT_KEYS = ("destination", "target_path", "output_path", "output_pdf", "pdf_path", "archive_path")
_TARGET_KEYS = ("path", "source", "source_path", "target", "directory")
_TARGET_LIST_KEYS = ("paths", "sources")


def record_targets(params, *, capability: str = "", workspace_root: str = "") -> tuple[str, ...]:
    """Paths a tool call names, for linking a failed attempt to the attempt that replaced it."""
    if not isinstance(params, dict):
        return ()
    if capability == "kde.apply_appearance":
        # The same setting and value, however it was spelled ("CachyOS Nord" refused, "CachyOSNord" applied).
        value = "".join(c for c in str(params.get("value") or "").casefold() if c.isalnum())
        return (f"ayar:{params.get('kind')}:{value}",) if value else ()
    if capability == "files.rename":
        source = params.get("source", "")
        name = params.get("new_name", "").strip().strip("\"'")
        if source and name and os.path.basename(name) == name:
            return (_effect_path(os.path.join(os.path.dirname(source), name), workspace_root),)
    out: list[str] = []
    for key in _OUTPUT_KEYS:
        value = params.get(key)
        if isinstance(value, str) and value.strip():
            out.append(value.strip())
    # A source is an input to copy/move/export. Its mere existence cannot prove their output.
    for key in (_TARGET_KEYS if not out else ("path",)):
        value = params.get(key)
        if isinstance(value, str) and value.strip():
            out.append(value.strip())
    if capability == _SCRIPT_CHECK:  # the checked script first, then the files it was run with
        support = params.get("support_files")
        for item in support if isinstance(support, (list, tuple)) else ():
            value = item.get("path") if isinstance(item, dict) else None
            if isinstance(value, str) and value.strip():
                out.append(value.strip())
    if not out:
        for key in _TARGET_LIST_KEYS:
            values = params.get(key)
            if isinstance(values, (list, tuple)):
                out.extend(v.strip() for v in values if isinstance(v, str) and v.strip())
    return tuple(dict.fromkeys(_effect_path(p, workspace_root) for p in out[:12]))


def _effect_path(path: str, workspace_root: str = "") -> str:
    return os.path.normpath(os.path.join(workspace_root, os.path.expanduser(path)))


def record_produced_targets(result: dict) -> tuple[str, ...]:
    """Capture output paths reported by the tool handler, independently of its input paths."""
    return tuple(dict.fromkeys(
        _effect_path(value)
        for key in ("created_path", "target_path", "absolute_path", "last_file", "pdf_path",
                    "output_path", "new_path", "destination")
        if isinstance(value := result.get(key), str) and os.path.isabs(value)
    ))


def _window_gone(data: dict[str, Any], window_id: Any) -> bool:
    """A verified step that reports this window closed, or a complete window list without it."""
    if data.get("window_closed") is True and data.get("window_id") == window_id:
        return True
    windows = data.get("windows")
    # A list cut at its 25-entry limit proves nothing about absent windows.
    return (isinstance(windows, list) and 0 < len(windows) < 25
            and all(isinstance(w, dict) and "window_id" in w for w in windows)
            and all(w.get("window_id") != window_id for w in windows))


def _app_windows_gone(lists: list[dict[str, Any]], app_id: Any) -> bool:
    """True when this application's windows were listed and the newest complete window list has none of them.

    Seeing them first proves that the list names this application the same way. A window without a name (a closing or
    notification surface) is told apart by its id.
    """
    wanted = str(app_id or "").removesuffix(".desktop").casefold()
    seen: set[Any] = set()
    gone = False
    for data in lists:
        windows = data.get("windows")
        if (not wanted or not isinstance(windows, list) or not 0 < len(windows) < 25
                or not all(isinstance(w, dict) and w.get("window_id") is not None for w in windows)):
            continue
        own = {w["window_id"] for w in windows
               if wanted in (str(w.get(k) or "").removesuffix(".desktop").casefold() for k in ("app_id", "wm_class"))}
        seen |= own
        gone = bool(seen) and not own and not any(w["window_id"] in seen for w in windows)
    return gone


def _same_call(previous: RuntimeToolRecord, current: RuntimeToolRecord) -> bool:
    if previous.capability != current.capability:
        return False
    if previous.arguments_digest or current.arguments_digest:
        return bool(previous.arguments_digest and previous.arguments_digest == current.arguments_digest)
    return previous.targets == current.targets


def failed_observation(record: RuntimeToolRecord) -> bool:
    if record.ok and record.capability == "desktop.wait_for_change" and record.data.get("fresh_image"):
        return False  # nothing changed while waiting, but the current screen was read
    if not record.ok or record.verified is False:
        return True
    count = record.data.get("read_failed")
    if isinstance(count, int) and count > 0:
        # Parallel multi-URL batch reads (e.g. web.read_pages reading 4 of 5 URLs) succeeded if read_ok > 0.
        read_ok = record.data.get("read_ok")
        if isinstance(read_ok, int) and read_ok > 0:
            return False
        pages = record.data.get("pages")
        if isinstance(pages, list) and any(isinstance(p, dict) and p.get("ok") for p in pages):
            return False
        return True
    return False


# The model's own declaration that part of the request was not done (defined in the base
# instructions), including common first-person statements that execution did not finish.
_DECLARED_PARTIAL_RE = re.compile(r"(?m)^\s*(?:[*_]{1,2})?Kısmi sonuç\s*:|(?i:\b(?:uygulayamadım|düzeltemedim|tamamlayamadım|doğrulayamadım|doğrulamadım|doğrulanamadı)\b)")


_UNVERIFIED_FACT_RE = re.compile(r"(?i)\bdoğrula(?:yamadım|madım|namadı)\b")


def declared_partial(answer: str, *, changed: bool = True) -> bool:
    """True when the model reports that it left part of the request undone. Used only to lower
    a turn from completed to partial, never to raise one.

    `changed=False`: nothing was changed in this turn. An open fact mentioned while offering the user a choice
    ("uyumunu doğrulayamadım … hangisi olsun?") is then honest advice, not unfinished work.
    """
    text = str(answer or "")
    lines = [line.strip(" *_") for line in text.splitlines() if line.strip()]
    if not changed and lines and lines[-1].endswith("?"):
        text = _UNVERIFIED_FACT_RE.sub("", text)
    return bool(_DECLARED_PARTIAL_RE.search(text))


def _named(records: list[Any]) -> str:
    """Which steps, in plain words: "1 işlem yapılamadı" told the reader nothing."""
    from ..plain_turkish import humanize_capability

    names = list(dict.fromkeys(humanize_capability(r.capability) for r in records))
    text = " ve ".join(names[:2]) if len(names) <= 2 else f"{names[0]}, {names[1]} ve {len(names) - 2} adım daha"
    return text[:1].lower().replace("i̇", "i") + text[1:] if text[1:2].islower() and text[0] not in "Iİ" else text


def family(capability: str) -> str:
    prefix = str(capability or "").split(".", 1)[0]
    return _FAMILY_BY_PREFIX.get(prefix, prefix)


def _is_preview_or_awaiting_approval(record: RuntimeToolRecord) -> bool:
    """True for preview/approval-card tool calls that did NOT mutate the system yet."""
    data = record.data if isinstance(record.data, dict) else {}
    if data.get("executed") is False:
        return True
    return any(
        bool(data.get(flag))
        for flag in (
            "awaiting_approval",
            "awaiting_authorization",
            "authorization_required",
            "ui_approval_card_opened",
            "requires_approval",
        )
    )


def _record_approval_status(record: RuntimeToolRecord) -> str:
    """Return 'awaiting_approval' or 'awaiting_authorization' when a tool call opened/paused for confirmation."""
    data = record.data if isinstance(record.data, dict) else {}
    if (
        data.get("awaiting_approval")
        or data.get("ui_approval_card_opened")
        or data.get("requires_approval")
        or (data.get("authorization_required") and data.get("executed") is False)
    ):
        return "awaiting_approval"
    if data.get("awaiting_authorization") or data.get("authorization_required"):
        return "awaiting_authorization"
    return ""


@dataclass
class TurnOutcome:
    status: str  # completed | awaiting_approval | awaiting_authorization | failed | declined
    unresolved: list[RuntimeToolRecord] = field(default_factory=list)
    superseded: list[RuntimeToolRecord] = field(default_factory=list)
    denied: list[RuntimeToolRecord] = field(default_factory=list)
    no_tool_succeeded: bool = False
    completed_changes: int = 0

    @property
    def only_denied(self) -> bool:
        return self.status == "declined"

    def note_tr(self) -> str:
        """User-facing line telling failure, partial success and unverified results apart."""
        if self.status != "failed":
            return ""
        if self.no_tool_succeeded:
            return "İşlem tamamlanamadı; hiçbir adım başarılı olmadı."
        failed = [r for r in self.unresolved if not r.ok]
        unverified = [r for r in self.unresolved if r.ok]
        parts = []
        if failed:
            parts.append(f"{_named(failed)} yapılamadı")
        if unverified:
            parts.append(f"{_named(unverified)} adımının sonucu doğrulanamadı")
        if self.completed_changes:
            return f"Kısmi sonuç: {self.completed_changes} işlem tamamlandı; " + "; ".join(parts) + "."
        return "En az bir işlemin sonucu doğrulanamadı." if not failed else "; ".join(parts).capitalize() + "."

    def build_transparency_summary(
        self,
        *,
        records: Iterable[RuntimeToolRecord] | None = None,
        is_read_only: Callable[[str], bool] | None = None,
        answer: str = "",
        status: str = "",
        plan_steps: list[dict[str, Any]] | None = None,
        checkpoint: dict[str, Any] | None = None,
        precondition_report: dict[str, Any] | None = None,
        ledger: Any | None = None,
        strategy_monitor: Any | None = None,
        interruption_reason: str = "",
        current_goal: str = "",
    ) -> dict[str, Any]:
        """Build a factual, user-facing transparency summary from this `TurnOutcome`."""
        return build_task_transparency_summary(
            outcome=self,
            records=records,
            is_read_only=is_read_only,
            answer=answer,
            status=status,
            plan_steps=plan_steps,
            checkpoint=checkpoint,
            precondition_report=precondition_report,
            ledger=ledger,
            strategy_monitor=strategy_monitor,
            interruption_reason=interruption_reason,
            current_goal=current_goal,
        )


def assess_turn_outcome(
    records: Iterable[RuntimeToolRecord],
    *,
    is_read_only: Callable[[str], bool],
) -> TurnOutcome:
    recs = list(records or [])
    denied = [r for r in recs if r.denied]
    executed = [r for r in recs if not r.denied]
    if recs and not executed:
        return TurnOutcome(status="declined", denied=denied)

    # Per family: index of the last successful read-only observation and last verified change.
    last_observation: dict[str, int] = {}
    last_verified_change: dict[str, int] = {}
    last_local_evidence = -1
    executed_changes: list[tuple[int, RuntimeToolRecord]] = []
    for idx, r in enumerate(recs):
        fam = family(r.capability)
        if r.denied:
            continue
        if is_read_only(r.capability):
            if not failed_observation(r) and r.capability not in _BLIND_UI_READS:
                last_observation[fam] = idx
                if fam not in _REMOTE_FAMILIES:
                    last_local_evidence = idx
            continue
        executed_changes.append((idx, r))
        if r.ok and r.verified is True:
            last_verified_change[fam] = idx
            if fam not in _REMOTE_FAMILIES:
                last_local_evidence = idx

    unresolved: list[RuntimeToolRecord] = []
    superseded: list[RuntimeToolRecord] = []
    for idx, r in executed_changes:
        fam = family(r.capability)
        later_change = last_verified_change.get(fam, -1) > idx
        later_observation = last_observation.get(fam, -1) > idx
        later_verified = [
            other for other in recs[idx + 1:] if not other.denied and other.ok and other.verified is True
        ]
        same_call = any(_same_call(r, other) for other in later_verified)
        targets = set(r.targets)
        produced = {
            path for other in later_verified if not is_read_only(other.capability)
            for path in other.produced_targets
        }
        # Every tool that writes a file counts (2026-12-22: a chart refused outside the workspace, then rendered there and
        # copied to the very path the user named, was still reported as not done).
        expects_file_output = (fam == "file" or r.capability == "web.download_file" or r.capability in _FILE_WRITERS
                               ) and r.capability not in _FILE_REMOVALS
        relocated = bool(r.intent_digest) and any(
            other.capability == r.capability and other.intent_digest == r.intent_digest
            for other in later_verified)
        data_r = r.data or {}
        # An input refused before anything was sent (focus not verified or policy-blocked extra step) changed nothing:
        # superseded when a verified step of the same family already succeeded (before or after).
        # Never hides a failure if no verified change of that family succeeded at all.
        same_family_verified = any(
            not other.denied and other.ok and other.verified is True
            and not is_read_only(other.capability) and family(other.capability) == fam
            for j, other in enumerate(recs) if j != idx
        )
        not_sent = (
            not r.ok
            and (data_r.get("input_sent") is False or data_r.get("blocked_by_policy") is True)
            and same_family_verified
        )
        # A close that could not confirm itself (e.g. a save dialog appeared) is done once a later verified check
        # shows the same application no longer running.
        closed_later = (not r.ok and r.capability in _APP_CLOSES and bool(data_r.get("app_id")) and any(
            (other.data or {}).get("app_id") == data_r.get("app_id") and (other.data or {}).get("running") is False
            for other in later_verified))
        # The same close is also done when the windows it left open are gone from a later complete window list.
        if not r.ok and r.capability in _APP_CLOSES and not closed_later:
            closed_later = _app_windows_gone([other.data or {} for other in later_verified
                                              if other.capability == "desktop.list_windows"], data_r.get("app_id"))
        # A script that failed in the sandbox is settled only by a later passing run that included that same script.
        script_passed_later = (not r.ok and r.capability == _SCRIPT_CHECK and bool(r.targets) and any(
            other.capability == _SCRIPT_CHECK and r.targets[0] in other.targets for other in later_verified))
        # A write refused before it created anything (its folder did not exist) is settled once a file of that same
        # name is written and verified elsewhere, even if the text was revised in between.
        written_elsewhere = (not r.ok and r.capability == "files.write_text" and len(r.targets) == 1
                             and not os.path.lexists(r.targets[0]) and any(
            other.capability == "files.write_text" and os.path.basename(r.targets[0]) in {
                os.path.basename(t) for t in other.targets} for other in later_verified))
        respelled = (not r.ok and bool(r.targets) and (r.targets[0].startswith("ayar:") or r.capability == "media.edit_image") and any(
            other.capability == r.capability and other.targets == r.targets for other in later_verified))
        # A click meant to close a window that first raised a dialog ("save changes?") is done once a later
        # verified step reports that same window gone.
        window_gone_later = (not r.ok and data_r.get("expected_window_close") is True
                             and data_r.get("window_id") is not None and any(
            _window_gone(other.data or {}, data_r.get("window_id")) for other in later_verified))
        recovered = (same_call or relocated or not_sent or closed_later or window_gone_later or script_passed_later or written_elsewhere or respelled
                     or (expects_file_output and bool(targets) and targets <= produced))
        if not (r.ok and r.verified is True) and recovered:
            superseded.append(r)
            continue
        if (r.data or {}).get("postcondition_failed"):
            unresolved.append(r)
            continue
        if r.ok:
            if r.verified is True:
                continue
            if r.capability == "desktop.paste_image" and data_r.get("image_offered"):
                # Read back from the screen later: this very picture was found in the window it was pasted into.
                if any(data_r.get("source_path") in ((other.data or {}).get("pictures_seen") or ()) for other in recs[idx + 1:]):
                    continue
                # A later unrelated UI observation cannot prove image insertion. The attempt is replaced only when this
                # same image was verifiably handed over another way and the screen was read again after that.
                replaced = any(
                    not other.denied and other.ok and other.verified is True and bool(targets & set(other.targets))
                    and (other.capability in _IMAGE_UPLOADS or bool((other.data or {}).get("bbcode")))
                    and last_observation.get(fam, -1) > j
                    for j, other in enumerate(recs) if j > idx)
                (superseded if replaced else unresolved).append(r)
                continue
            if fam == "file" and targets:
                unresolved.append(r)
                continue
            own_frame = bool(data_r.get("fresh_image")) and (
                r.capability == "desktop.scroll" or r.capability not in _TRANSIENT_INPUT)
            if later_change or later_observation or own_frame:
                continue
            # Typing/saving in an app is naturally confirmed by reading the saved file afterwards.
            if r.capability in _TRANSIENT_INPUT and last_local_evidence > idx:
                continue
            # A batch is the same UI input in one call: its effect may be read back through the clipboard or a file.
            # An observation inside the same call counts like one sent right after it.
            if r.capability == "desktop.run_batch" and (data_r.get("observed_after_input") is True or any(
                    last_observation.get(f, -1) > idx or last_verified_change.get(f, -1) > idx
                    for f in ("clipboard", "file"))):
                continue
            unresolved.append(r)
            continue
        if r.capability in _TRANSIENT_INPUT and later_observation and any(
            j > idx and not x.denied and x.ok and not is_read_only(x.capability) and family(x.capability) == fam
            for j, x in enumerate(recs)
        ):
            superseded.append(r)
            continue
        unresolved.append(r)

    no_tool_succeeded = bool(executed) and not any(r.ok for r in executed)
    if unresolved or no_tool_succeeded:
        status = "failed"
    else:
        approval_statuses = [_record_approval_status(r) for r in executed if r.ok]
        if "awaiting_approval" in approval_statuses:
            status = "awaiting_approval"
        elif "awaiting_authorization" in approval_statuses:
            status = "awaiting_authorization"
        else:
            status = "completed"
    for idx, record in enumerate(recs):
        if not record.denied and is_read_only(record.capability) and failed_observation(record):
            later = recs[idx + 1:]
            same_recovered = any(
                not other.denied and not failed_observation(other) and _same_call(record, other)
                for other in later
            )
            # Alternative-tool recovery: an earlier failed read-only check was cleanly worked around by a later
            # successful tool call (same family or verified progress) and the turn finished with zero unresolved items.
            fam_rec = family(record.capability)
            alt_recovered = (
                status in ("completed", "awaiting_approval", "awaiting_authorization")
                and not unresolved
                and any(
                    not other.denied and other.ok and (
                        (is_read_only(other.capability) and not failed_observation(other) and family(other.capability) == fam_rec)
                        or (not is_read_only(other.capability) and other not in unresolved)
                    )
                    for other in later
                )
            )
            if same_recovered or alt_recovered:
                superseded.append(record)
    completed_changes = sum(
        1 for _, r in executed_changes
        if r.ok and r not in unresolved and r not in superseded and not _is_preview_or_awaiting_approval(r)
    )
    return TurnOutcome(status=status, unresolved=unresolved, superseded=superseded, denied=denied,
                       no_tool_succeeded=no_tool_succeeded, completed_changes=completed_changes)


def incomplete_status(
    outcome: TurnOutcome,
    answer: str,
    records: Iterable[RuntimeToolRecord],
    *,
    is_read_only: Callable[[str], bool],
) -> str:
    """Status of a turn that did not fully complete: "partial" or "failed".

    A verified change makes it partial. Without one, verified read-only results (measurements, readings) count
    only when the answer itself reports that part of the request was left undone: the work was real and the
    owner was told what is missing. Nothing succeeding is always a failure."""
    if outcome.no_tool_succeeded:
        return "failed"
    if outcome.completed_changes:
        return "partial"
    observed = any(
        not r.denied and is_read_only(r.capability) and r.ok and r.verified is True and not failed_observation(r)
        for r in records or ()
    )
    return "partial" if observed and declared_partial(answer) else "failed"


_TRANSPARENCY_STATUS_LABELS_TR: dict[str, str] = {
    "completed": "Tamamlandı",
    "partial": "Kısmi sonuç",
    "paused": "Duraklatıldı",
    "interrupted": "Kesintiye uğradı",
    "failed": "Tamamlanamadı",
    "declined": "Onaylanmadı",
    "cancelled": "İptal edildi",
    "awaiting_approval": "Onay bekliyor",
    "awaiting_authorization": "Yetkilendirme bekleniyor",
    "running": "Çalışıyor",
}


@dataclass
class TaskTransparencySummary:
    """Factual user-facing task status summary (strictly no fabricated percentage or ETA)."""

    status: str
    status_label_tr: str
    completed_steps: list[str] = field(default_factory=list)
    current_step: str = ""
    remaining_steps: list[str] = field(default_factory=list)
    artifacts_created: list[dict[str, Any]] = field(default_factory=list)
    alternatives_tried: list[dict[str, Any]] = field(default_factory=list)
    can_resume: bool = False
    show_resume_actions: bool = False
    resume_hint: str = ""
    has_side_effects: bool = False
    side_effects_summary: list[str] = field(default_factory=list)
    checkpoint_id: str = ""
    recovery_options: list[dict[str, Any]] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "status_label_tr": self.status_label_tr,
            "completed_steps": list(self.completed_steps),
            "current_step": self.current_step,
            "remaining_steps": list(self.remaining_steps),
            "artifacts_created": [dict(a) for a in self.artifacts_created],
            "alternatives_tried": [dict(a) for a in self.alternatives_tried],
            "can_resume": bool(self.can_resume),
            "show_resume_actions": bool(self.show_resume_actions),
            "resume_hint": self.resume_hint,
            "has_side_effects": bool(self.has_side_effects),
            "side_effects_summary": list(self.side_effects_summary),
            "checkpoint_id": self.checkpoint_id,
            "recovery_options": [dict(o) for o in self.recovery_options],
        }


def _dedup_clean_steps(items: Iterable[str], *, limit: int = 12) -> list[str]:
    from .task_context import sanitize_checkpoint_text

    out: list[str] = []
    seen: set[str] = set()
    for raw in items:
        clean, _ = sanitize_checkpoint_text(str(raw or ""), max_len=180)
        if not clean:
            continue
        key = clean.casefold()
        if key not in seen:
            seen.add(key)
            out.append(clean)
        if len(out) >= limit:
            break
    return out


def build_task_transparency_summary(
    *,
    outcome: TurnOutcome | None = None,
    records: Iterable[RuntimeToolRecord] | None = None,
    is_read_only: Callable[[str], bool] | None = None,
    answer: str = "",
    status: str = "",
    plan_steps: list[dict[str, Any]] | None = None,
    checkpoint: dict[str, Any] | None = None,
    precondition_report: dict[str, Any] | None = None,
    ledger: Any | None = None,
    strategy_monitor: Any | None = None,
    interruption_reason: str = "",
    current_goal: str = "",
) -> dict[str, Any]:
    """Build a truthful, real-data task transparency summary for UI & chat reporting.

    Never fabricates completion percentages or estimated completion times (ETA).
    All fields are derived strictly from observed plan steps, tool records, strategy monitor
    alternative attempts, completion ledger criteria, and persisted checkpoints.
    """
    from ..plain_turkish import humanize_capability
    from ..safety_constitution import _CREDENTIAL_PATH_RE
    from .task_context import (
        _checkpoint_goals_match,
        _infer_artifact_kind,
        build_user_recovery_options,
        classify_side_effect_kind,
        sanitize_checkpoint_text,
        verify_resume_preconditions,
    )

    recs = list(records or ())
    ro_fn = is_read_only if callable(is_read_only) else (lambda _cap: False)
    eff_outcome = outcome
    if eff_outcome is None and recs:
        eff_outcome = assess_turn_outcome(recs, is_read_only=ro_fn)

    raw_cp = checkpoint if isinstance(checkpoint, dict) else None
    active_goal = str(current_goal or "").strip() or str(getattr(ledger, "user_prompt", "") or "").strip()
    cp_matches_turn = True
    if raw_cp is not None and active_goal and str(raw_cp.get("goal") or "").strip():
        cp_matches_turn = _checkpoint_goals_match(str(raw_cp.get("goal") or ""), active_goal)
    cp = raw_cp if cp_matches_turn else None
    cp_id = str((cp or {}).get("checkpoint_id") or "")

    # 1. Determine real status (never upgrade an incomplete/failed turn to completed;
    # never downgrade awaiting_approval / awaiting_authorization / running to partial)
    eff_status = str(status or "").strip().lower()
    if not eff_status:
        if eff_outcome is not None and eff_outcome.status in ("awaiting_approval", "awaiting_authorization"):
            eff_status = eff_outcome.status
        elif cp and str(cp.get("status") or "").strip().lower() in (
            "interrupted", "paused", "partial", "cancelled", "failed", "completed",
            "awaiting_approval", "awaiting_authorization", "running",
        ):
            eff_status = str(cp.get("status") or "").strip().lower()
        elif eff_outcome is not None:
            if eff_outcome.status == "failed":
                eff_status = incomplete_status(eff_outcome, answer, recs, is_read_only=ro_fn)
            elif eff_outcome.status == "declined":
                eff_status = "declined"
            elif declared_partial(answer, changed=bool(eff_outcome.completed_changes)):
                eff_status = "partial"
            else:
                eff_status = "completed"
        else:
            eff_status = "partial" if declared_partial(answer, changed=False) else "completed"
    if eff_status not in _TRANSPARENCY_STATUS_LABELS_TR:
        eff_status = "partial"

    # 2. Collect real completed, active (`current_step`), and remaining steps
    completed_raw: list[str] = []
    remaining_raw: list[str] = []
    current_step = ""

    eff_plan = list(plan_steps or ())
    if not eff_plan and strategy_monitor is not None:
        mon_plan = getattr(strategy_monitor, "plan_steps", None)
        if isinstance(mon_plan, list):
            eff_plan = list(mon_plan)

    for step in eff_plan:
        if not isinstance(step, dict):
            continue
        title = str(step.get("step") or step.get("title") or "").strip()
        st = str(step.get("status") or "").strip().lower()
        if not title:
            continue
        if st == "completed":
            completed_raw.append(title)
        elif st == "in_progress":
            if not current_step:
                current_step = title
            remaining_raw.append(title)
        elif st in ("pending", "blocked"):
            remaining_raw.append(title)

    if cp:
        for s in (cp.get("completed_steps") or []):
            if str(s or "").strip():
                completed_raw.append(str(s))
        if eff_status != "completed":
            for s in (cp.get("pending_steps") or []):
                if str(s or "").strip():
                    remaining_raw.append(str(s))

    if ledger is not None:
        for s in (getattr(ledger, "checkpoint_completed_steps", ()) or ()):
            completed_raw.append(str(s))
        for s in (getattr(ledger, "checked_steps", {}) or {}).values():
            completed_raw.append(str(s))

    # Fall back to observed verified tool records when no plan/checkpoint steps were declared
    if not completed_raw and recs:
        superseded_ids = {id(r) for r in (eff_outcome.superseded if eff_outcome else ())}
        unresolved_ids = {id(r) for r in (eff_outcome.unresolved if eff_outcome else ())}
        for r in recs:
            if r.denied or not r.ok or id(r) in superseded_ids or id(r) in unresolved_ids:
                continue
            if r.verified is True or not ro_fn(r.capability):
                label = humanize_capability(r.capability)
                if label:
                    completed_raw.append(label)

    if eff_outcome is not None and eff_status != "completed":
        for r in eff_outcome.unresolved:
            label = humanize_capability(r.capability)
            if label:
                remaining_raw.append(f"{label} (tamamlanmadı)" if not r.ok else f"{label} (doğrulanmadı)")

    # 2b. Humanize raw technical identifiers for user-facing card text (logs keep raw names).
    def _humanize_step_tr(text: str) -> str:
        s = str(text or "").strip()
        if not s:
            return ""
        s = s.replace("user_takeover", "kullanıcı müdahalesi")
        for cap_tok in set(re.findall(r"\b(?:desktop|browser|files|media|office|admin|system|packages|kde|web)\.[a-z_]+\b", s)):
            s = s.replace(cap_tok, humanize_capability(cap_tok))
        return s

    completed_steps = [_humanize_step_tr(s) for s in _dedup_clean_steps(completed_raw, limit=12)]
    completed_cf = {s.casefold() for s in completed_steps}
    if eff_status == "completed":
        remaining_steps: list[str] = []
        current_step = ""
    else:
        remaining_steps = [
            _humanize_step_tr(s) for s in _dedup_clean_steps(remaining_raw, limit=12)
            if _humanize_step_tr(s).casefold() not in completed_cf
        ]
        if current_step:
            current_step, _ = sanitize_checkpoint_text(_humanize_step_tr(current_step), max_len=180)
        elif remaining_steps:
            current_step = remaining_steps[0]

    # 2c. Independent multi-target goal verification via IndependentOutcomeVerifier (never trust bare tool counts).
    goal_report: dict[str, Any] | None = None
    _goal_targets = (cp.get("metadata") or {}).get("goal_targets") if isinstance(cp, dict) and isinstance(cp.get("metadata"), dict) else None
    if isinstance(_goal_targets, list) and _goal_targets:
        try:
            from .hybrid_loop import IndependentOutcomeVerifier
            goal_report = IndependentOutcomeVerifier().verify_goal_outcomes(_goal_targets)
            if eff_status == "completed" and not goal_report.get("all_passed"):
                eff_status = "partial"
                if not remaining_steps:
                    remaining_steps = [
                        _humanize_step_tr(str(t.get("reason_tr") or t.get("target") or ""))
                        for t in (goal_report.get("targets") or [])
                        if not t.get("passed")
                    ][:6]
        except Exception:
            goal_report = None

    # 2d. Never mark completed while any side-effecting step in checkpoint step_ledger remains 'belirsiz' or 'kalan'.
    if isinstance(cp, dict) and isinstance(cp.get("step_ledger"), list) and eff_status == "completed":
        uncertain_or_open = [
            s for s in cp["step_ledger"]
            if isinstance(s, dict) and s.get("status") in ("belirsiz", "kalan")
        ]
        if uncertain_or_open:
            eff_status = "partial"
            for s in uncertain_or_open[:6]:
                lbl = _humanize_step_tr(str(s.get("title") or s.get("capability") or ""))
                if lbl and lbl not in remaining_steps:
                    remaining_steps.append(f"{lbl} ({s.get('status')})")

    # 3. Collect real created artifacts (disk-aware, secret-path filtered)
    artifacts_by_path: dict[str, dict[str, Any]] = {}

    def _add_artifact(path_str: str, *, kind: str = "", label: str = "", verified: bool = True) -> None:
        p = str(path_str or "").strip()
        if not p or _CREDENTIAL_PATH_RE.search(p):
            return
        p_norm = os.path.normpath(p) if os.path.isabs(p) else p
        exists = False
        try:
            exists = os.path.isfile(p_norm) and not os.path.islink(p_norm)
        except OSError:
            exists = False
        name = os.path.basename(p_norm) or p_norm
        clean_lbl, _ = sanitize_checkpoint_text(label or name, max_len=140)
        artifacts_by_path[p_norm] = {
            "path": p_norm[:320],
            "name": name[:120],
            "kind": _infer_artifact_kind(p_norm, kind),
            "label": clean_lbl,
            "verified": bool(verified),
            "exists": exists,
        }

    if cp:
        for art in (cp.get("verified_artifacts") or []):
            if isinstance(art, dict) and art.get("path"):
                _add_artifact(
                    str(art.get("path")),
                    kind=str(art.get("kind") or ""),
                    label=str(art.get("label") or ""),
                    verified=bool(art.get("verified", True)),
                )
    if strategy_monitor is not None:
        for ap in (getattr(strategy_monitor, "artifacts_created", ()) or ()):
            _add_artifact(str(ap))
    for r in recs:
        if r.denied or not r.ok:
            continue
        for p in (r.produced_targets or ()):
            _add_artifact(str(p), verified=(r.verified is not False))
        if family(r.capability) == "file" and r.capability not in _FILE_REMOVALS and r.verified is True:
            for t in (r.targets or ()):
                if os.path.isabs(str(t)):
                    _add_artifact(str(t), verified=True)
    artifacts_created = list(artifacts_by_path.values())[-12:]

    # 4. Collect real alternatives tried after failures (no fabricated attempts)
    alt_seen: set[tuple[str, str]] = set()
    alternatives_tried: list[dict[str, Any]] = []

    def _add_alt(failed_method: str, alternative: str, *, succeeded: bool | None, note_tr: str) -> None:
        fm = str(failed_method or "").strip()
        alt = str(alternative or "").strip()
        if not fm or not alt:
            return
        key = (fm.casefold(), alt.casefold())
        if key in alt_seen:
            return
        alt_seen.add(key)
        clean_note, _ = sanitize_checkpoint_text(note_tr, max_len=200)
        entry: dict[str, Any] = {
            "failed_method": fm,
            "alternative": alt,
            "note_tr": clean_note,
        }
        if succeeded is not None:
            entry["succeeded"] = bool(succeeded)
        alternatives_tried.append(entry)

    if strategy_monitor is not None and hasattr(strategy_monitor, "export_alternatives_tried"):
        for item in (strategy_monitor.export_alternatives_tried() or ()):
            if isinstance(item, dict):
                _add_alt(
                    str(item.get("failed_method") or ""),
                    str(item.get("alternative") or ""),
                    succeeded=item.get("succeeded"),
                    note_tr=str(item.get("note_tr") or ""),
                )

    # Also detect real cross-tool recovery from superseded failures -> later successful different tool
    if eff_outcome is not None and eff_outcome.superseded and recs:
        for sup in eff_outcome.superseded:
            if sup.ok:
                continue
            sup_fam = family(sup.capability)
            try:
                sup_idx = recs.index(sup)
            except ValueError:
                sup_idx = -1
            for later in recs[sup_idx + 1:] if sup_idx >= 0 else ():
                if later.denied or not later.ok or later.capability == sup.capability:
                    continue
                if family(later.capability) == sup_fam or later.capability.startswith(("browser.", "desktop.", "files.")):
                    _add_alt(
                        sup.capability,
                        later.capability,
                        succeeded=True,
                        note_tr=f"'{sup.capability}' başarısız olduktan sonra '{later.capability}' ile devam edildi.",
                    )
                    break

    if cp:
        for fm in (cp.get("failed_methods") or []):
            if not isinstance(fm, dict):
                continue
            m_name = str(fm.get("method") or "").strip()
            sugg = str(fm.get("suggested_alternative_tr") or "").strip()
            if m_name and sugg and not any(a.get("failed_method") == m_name for a in alternatives_tried):
                _add_alt(m_name, "önerilen alternatif", succeeded=None, note_tr=sugg)

    # 5. Real side effects (write/send/install/publish/delete/modify)
    side_effects_summary: list[str] = []
    seen_se: set[str] = set()

    def _add_se(text_tr: str) -> None:
        clean, _ = sanitize_checkpoint_text(text_tr, max_len=180)
        if clean and clean.casefold() not in seen_se:
            seen_se.add(clean.casefold())
            side_effects_summary.append(clean)

    if cp:
        for se in (cp.get("completed_side_effects") or []):
            if isinstance(se, dict):
                k = str(se.get("kind") or "").strip()
                txt = str(se.get("summary_tr") or se.get("action") or "").strip()
                _add_se(f"[{k}] {txt}" if k and txt and not txt.startswith("[") else txt)
        for wf in (cp.get("written_files") or []):
            wf_name = os.path.basename(str(wf or "").strip())
            if wf_name:
                _add_se(f"Dosya yazıldı: {wf_name}")

    for r in recs:
        if r.denied or not r.ok or ro_fn(r.capability) or _is_preview_or_awaiting_approval(r):
            continue
        kind = classify_side_effect_kind(r.capability)
        if kind in ("write", "send", "install", "publish", "delete", "modify"):
            lbl = humanize_capability(r.capability)
            tgt = os.path.basename(str(r.produced_targets[0])) if r.produced_targets else ""
            _add_se(f"{lbl}: {tgt}" if tgt else lbl)

    has_side_effects = bool(
        side_effects_summary
        or (eff_outcome is not None and eff_outcome.completed_changes > 0)
        or (cp and (cp.get("completed_side_effects") or cp.get("written_files")))
    )

    # 6. Resume eligibility & honest Turkish resume hint (grounded in checkpoint preconditions when available)
    can_resume = False
    show_resume_actions = False
    resume_hint = ""
    recovery_options: list[dict[str, Any]] = []

    if eff_status == "completed":
        can_resume = False
        show_resume_actions = False
        resume_hint = ""
    elif eff_status in ("awaiting_approval", "awaiting_authorization"):
        can_resume = False
        show_resume_actions = False
        recovery_options = []
        resume_hint = (
            "İşlem kartından onay verdiğinizde devam eder."
            if eff_status == "awaiting_approval"
            else "Sistem yetkilendirmesi tamamlandığında işlem devam eder."
        )
    elif eff_status == "running":
        can_resume = False
        show_resume_actions = False
        resume_hint = ""
    elif eff_status == "cancelled":
        can_resume = False
        show_resume_actions = False
        resume_hint = "Görev iptal edildi; mevcut dosyalar korunur, otomatik devam ettirilmez."
    elif cp is not None:
        report = precondition_report or verify_resume_preconditions(cp)
        rec_opts = build_user_recovery_options(
            cp,
            precondition_report=report,
            interruption_reason=interruption_reason or str(cp.get("interruption_reason") or ""),
        )
        can_resume = bool(rec_opts.get("can_resume", False))
        show_resume_actions = can_resume
        recovery_options = list(rec_opts.get("options") or [])
        if can_resume:
            if goal_report and goal_report.get("total", 0) > 0:
                resume_hint = (
                    f"{goal_report['passed_count']}/{goal_report['total']} hedef doğrulandı. "
                    "'Devam Et' ile kalan hedefleri sürdürebilirsiniz."
                )
            elif artifacts_created:
                resume_hint = f"{len(artifacts_created)} dosya korundu. 'Devam Et' ile kalınan yerden sürdürebilirsiniz."
            else:
                resume_hint = "'Devam Et' ile kalınan yerden sürdürebilirsiniz."
        else:
            blocking = list(rec_opts.get("blocking_reasons") or [])
            resume_hint = blocking[0] if blocking else "Kontrol noktası şu an doğrudan devam için uygun değil."
    elif eff_status == "declined":
        can_resume = True
        show_resume_actions = True
        resume_hint = "İşlem kullanıcı onayı olmadan çalıştırılmadı; onay verdiğinizde devam edilebilir."
    else:
        # An unpersisted result has no checkpoint to resume.
        can_resume = False
        show_resume_actions = False

    summary = TaskTransparencySummary(
        status=eff_status,
        status_label_tr=_TRANSPARENCY_STATUS_LABELS_TR.get(eff_status, "Kısmi sonuç"),
        completed_steps=completed_steps,
        current_step=current_step,
        remaining_steps=remaining_steps,
        artifacts_created=artifacts_created,
        alternatives_tried=alternatives_tried[:8],
        can_resume=can_resume,
        show_resume_actions=show_resume_actions,
        resume_hint=resume_hint,
        has_side_effects=has_side_effects,
        side_effects_summary=side_effects_summary[:8],
        checkpoint_id=cp_id,
        recovery_options=recovery_options,
    )
    return summary.to_dict()


def summarize_step_ledger(
    records: Iterable[RuntimeToolRecord] | None = None,
    *,
    plan_steps: list[dict[str, Any]] | None = None,
    is_read_only: Callable[[str], bool] | None = None,
    interrupted: bool = False,
) -> dict[str, Any]:
    """Return grouped (`bitti`, `belirsiz`, `kalan`) step status summary from real execution records."""
    from .continuation import build_step_ledger

    entries = build_step_ledger(
        list(records or ()),
        plan_steps,
        is_read_only=is_read_only,
        interrupted=interrupted,
    )
    grouped: dict[str, list[dict[str, Any]]] = {"bitti": [], "belirsiz": [], "kalan": []}
    for entry in entries:
        st = str(entry.get("status") or "kalan")
        grouped.setdefault(st, []).append(entry)
    return {
        "bitti": grouped.get("bitti", []),
        "belirsiz": grouped.get("belirsiz", []),
        "kalan": grouped.get("kalan", []),
        "entries": entries,
    }
