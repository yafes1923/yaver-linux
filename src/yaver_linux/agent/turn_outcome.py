"""Turn-end reconciliation: decide a turn's real outcome from its tool records.

The task outcome is judged by the final state of each effect, not by the status of every
intermediate call:

* A state-changing call whose result was independently verified is resolved.
* An unverified call is resolved by later evidence in the same family of work: a successful
  read-only observation (screen/window read for UI input, a file read/listing for file
  writes), a later verified change, or the input's own fresh screen frame.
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
    "browser.navigate", "browser.click_element", "desktop.drag", "desktop.hover", "desktop.perform_action",
    "desktop.open_path", "desktop.launch_app",
})

_FAMILY_BY_PREFIX = {
    "files": "file", "office": "file", "archive": "file", "documents": "file",
    "desktop": "ui", "interaction": "ui", "browser": "ui", "video": "ui",
}
_FILE_REMOVALS = frozenset({"files.trash", "files.trash_batch"})
_APP_CLOSES = frozenset({"desktop.close_app"})


_OUTPUT_KEYS = ("destination", "target_path", "output_path", "output_pdf", "pdf_path", "archive_path")
_TARGET_KEYS = ("path", "source", "source_path", "target", "directory")
_TARGET_LIST_KEYS = ("paths", "sources")


def record_targets(params, *, capability: str = "", workspace_root: str = "") -> tuple[str, ...]:
    """Paths a tool call names, for linking a failed attempt to the attempt that replaced it."""
    if not isinstance(params, dict):
        return ()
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


def _same_call(previous: RuntimeToolRecord, current: RuntimeToolRecord) -> bool:
    if previous.capability != current.capability:
        return False
    if previous.arguments_digest or current.arguments_digest:
        return bool(previous.arguments_digest and previous.arguments_digest == current.arguments_digest)
    return previous.targets == current.targets


def failed_observation(record: RuntimeToolRecord) -> bool:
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


def declared_partial(answer: str) -> bool:
    """True when the model reports that it left part of the request undone. Used only to lower
    a turn from completed to partial, never to raise one."""
    return bool(_DECLARED_PARTIAL_RE.search(str(answer or "")))


def family(capability: str) -> str:
    prefix = str(capability or "").split(".", 1)[0]
    return _FAMILY_BY_PREFIX.get(prefix, prefix)


@dataclass
class TurnOutcome:
    status: str  # completed | failed | declined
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
            parts.append(f"{len(failed)} işlem yapılamadı")
        if unverified:
            parts.append(f"{len(unverified)} işlemin sonucu doğrulanamadı")
        if self.completed_changes:
            return f"Kısmi sonuç: {self.completed_changes} işlem tamamlandı; " + "; ".join(parts) + "."
        return "En az bir işlemin sonucu doğrulanamadı." if not failed else "; ".join(parts).capitalize() + "."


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
    last_any_evidence = -1
    executed_changes: list[tuple[int, RuntimeToolRecord]] = []
    for idx, r in enumerate(recs):
        fam = family(r.capability)
        if r.denied:
            continue
        if is_read_only(r.capability):
            if not failed_observation(r):
                last_observation[fam] = idx
                last_any_evidence = idx
            continue
        executed_changes.append((idx, r))
        if r.ok and r.verified is True:
            last_verified_change[fam] = idx
            last_any_evidence = idx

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
        expects_file_output = (fam == "file" or r.capability == "web.download_file") and r.capability not in _FILE_REMOVALS
        relocated = bool(r.intent_digest) and any(
            other.capability == r.capability and other.intent_digest == r.intent_digest
            for other in later_verified)
        data_r = r.data or {}
        # An input refused before anything was sent (focus not verified) changed nothing; a later successful
        # step of the same family carries the task on.
        not_sent = (not r.ok and data_r.get("input_sent") is False and any(
            family(other.capability) == fam and not is_read_only(other.capability) for other in later_verified))
        # A close that could not confirm itself (e.g. a save dialog appeared) is done once a later verified check
        # shows the same application no longer running.
        closed_later = (not r.ok and r.capability in _APP_CLOSES and bool(data_r.get("app_id")) and any(
            (other.data or {}).get("app_id") == data_r.get("app_id") and (other.data or {}).get("running") is False
            for other in later_verified))
        # A click meant to close a window that first raised a dialog ("save changes?") is done once a later
        # verified step reports that same window gone.
        window_gone_later = (not r.ok and data_r.get("expected_window_close") is True
                             and data_r.get("window_id") is not None and any(
            _window_gone(other.data or {}, data_r.get("window_id")) for other in later_verified))
        recovered = (same_call or relocated or not_sent or closed_later or window_gone_later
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
                # A later unrelated UI observation cannot prove image insertion.
                unresolved.append(r)
                continue
            if fam == "file" and targets:
                unresolved.append(r)
                continue
            if later_change or later_observation or bool((r.data or {}).get("fresh_image")):
                continue
            # Typing/saving in an app is naturally confirmed by reading the saved file afterwards.
            if r.capability in _TRANSIENT_INPUT and last_any_evidence > idx:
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
    status = "failed" if (unresolved or no_tool_succeeded) else "completed"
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
                status == "completed"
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
    completed_changes = sum(1 for _, r in executed_changes if r.ok and r not in unresolved and r not in superseded)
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
