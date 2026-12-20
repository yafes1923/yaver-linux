"""Lightweight, bounded runtime strategy reassessment, completion & resource monitor.

Tracks per-turn tool-call patterns in O(1) without extra model calls or reflection loops.
When repetitive, resource-heavy, stagnant, or background-window desktop interaction patterns
are detected, returns a single concise Turkish reassessment note (at most once per pattern
per turn) so the model can discover cheaper interface affordances, focus background windows,
and verify requested deliverables before concluding.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import re
from typing import Any


def _elide_middle(text: str, budget: int) -> tuple[str, int]:
    """Keep head + tail of a verbose string so root-cause errors and log tails survive truncation."""
    if len(text) <= budget:
        return text, 0
    if budget < 120:
        return text[:budget], len(text) - budget
    omitted = len(text) - budget
    marker = f"\n... [{omitted} karakter atlandı; tam kanıt için daraltılmış sorgu/satır aralığı kullan] ...\n"
    usable = max(60, budget - len(marker))
    head_len = int(usable * 0.40)
    tail_len = usable - head_len
    return text[:head_len] + marker + text[-tail_len:], omitted


def truncate_tool_payload(
    cleaned_data: dict[str, Any],
    *,
    capability: str,
    ok: bool,
    summary: str,
    max_chars: int = 7000,
) -> str:
    """Evidence-preserving structured JSON truncation for tool outputs exceeding `max_chars`.

    Never discards the entire JSON payload when a diagnostic tool returns >7 KB.
    Always preserves error/warning/metadata fields and applies head+tail middle-elision
    to verbose text and list fields so the model still sees actual errors and log tails.
    """
    full_text = json.dumps(cleaned_data, ensure_ascii=False, default=str, separators=(",", ":"))
    if len(full_text) <= max_chars:
        return full_text

    original_chars = len(full_text)
    priority_keys = (
        "ok", "verified", "capability", "error", "error_category", "safe_alternatives",
        "strategy_note", "returncode", "exit_code", "status", "path", "unit", "target",
        "count", "total", "warnings", "matched", "active", "state",
    )
    out: dict[str, Any] = {"ok": ok, "capability": capability}
    for k in priority_keys:
        if k in cleaned_data and k not in out:
            val = cleaned_data[k]
            if isinstance(val, str):
                out[k] = val[:600]
            elif isinstance(val, list):
                out[k] = val[:10]
            else:
                out[k] = val
    if summary and "summary" not in out:
        out["summary"] = str(summary)[:600]

    # Budget remaining characters across verbose diagnostic fields using head+tail elision
    remaining_keys = [k for k in cleaned_data if k not in out]
    out["data_truncated"] = True
    out["original_chars"] = original_chars
    out["omitted_evidence_hint"] = (
        "Çıktı kısaltıldı; hata ve baş/son bağlamı korundu. "
        "Atlanan bölüm gerekirse daha dar filtre, satır aralığı veya alt hedefle tekrar sorgula."
    )
    base_len = len(json.dumps(out, ensure_ascii=False, default=str, separators=(",", ":")))
    budget = max(800, max_chars - base_len - 180)
    omitted_total = 0

    if remaining_keys:
        per_key = max(350, budget // max(1, min(len(remaining_keys), 6)))
        for k in remaining_keys:
            if budget <= 120:
                omitted_total += len(json.dumps(cleaned_data[k], ensure_ascii=False, default=str))
                continue
            val = cleaned_data[k]
            alloc = min(per_key, budget)
            if isinstance(val, str):
                elided, om = _elide_middle(val, alloc)
                out[k] = elided
                omitted_total += om
                budget -= len(elided) + len(k) + 8
            elif isinstance(val, list):
                if len(val) <= 6:
                    s_val = json.dumps(val, ensure_ascii=False, default=str, separators=(",", ":"))
                    if len(s_val) <= alloc:
                        out[k] = val
                        budget -= len(s_val) + len(k) + 8
                        continue
                head_items = val[:3]
                tail_items = val[-3:] if len(val) > 3 else []
                omitted_items = max(0, len(val) - len(head_items) - len(tail_items))
                compact_list = {
                    "total_items": len(val),
                    "omitted_items": omitted_items,
                    "head": head_items,
                    "tail": tail_items,
                }
                s_val = json.dumps(compact_list, ensure_ascii=False, default=str, separators=(",", ":"))
                if len(s_val) > alloc:
                    elided, om = _elide_middle(s_val, alloc)
                    out[k] = elided
                    omitted_total += om
                    budget -= len(elided) + len(k) + 8
                else:
                    out[k] = compact_list
                    omitted_total += omitted_items
                    budget -= len(s_val) + len(k) + 8
            elif isinstance(val, dict):
                s_val = json.dumps(val, ensure_ascii=False, default=str, separators=(",", ":"))
                if len(s_val) <= alloc:
                    out[k] = val
                    budget -= len(s_val) + len(k) + 8
                else:
                    elided, om = _elide_middle(s_val, alloc)
                    out[k] = elided
                    omitted_total += om
                    budget -= len(elided) + len(k) + 8
            else:
                out[k] = val
                budget -= 24

    out["omitted_chars"] = max(0, original_chars - len(json.dumps(out, ensure_ascii=False, default=str, separators=(",", ":"))))
    final_text = json.dumps(out, ensure_ascii=False, default=str, separators=(",", ":"))
    if len(final_text) > max_chars + 400:
        # Hard safety cap while still preserving error + head/tail summary
        safe_out = {
            "ok": ok,
            "capability": capability,
            "data_truncated": True,
            "original_chars": original_chars,
            "error": str(cleaned_data.get("error") or "")[:600],
            "error_category": str(cleaned_data.get("error_category") or ""),
            "safe_alternatives": list(cleaned_data.get("safe_alternatives") or [])[:4],
            "strategy_note": str(cleaned_data.get("strategy_note") or "")[:400],
            "summary": _elide_middle(str(summary or ""), max(600, max_chars - 1600))[0],
            "omitted_evidence_hint": out["omitted_evidence_hint"],
        }
        final_text = json.dumps(safe_out, ensure_ascii=False, default=str, separators=(",", ":"))
    return final_text


def compact_record_data(raw_data: dict[str, Any] | None) -> dict[str, Any]:
    """Keep RuntimeToolRecord.data bounded in RAM across long multi-step turns (100+ calls)."""
    if not isinstance(raw_data, dict):
        return {}
    drop_keys = frozenset({
        "image_data_url", "data_url", "png_data_url", "screenshot_data_url",
        "raw_html", "raw_text", "content", "text", "stdout", "stderr", "boxes", "clipboard_text",
    })
    source_list_keys = frozenset({"citations", "sources", "results", "pages", "items"})
    source_item_fields = (
        "url", "href", "title", "domain", "host", "source",
        "published", "date", "published_source", "provenance", "provider", "ok", "snippet",
    )
    out: dict[str, Any] = {}
    for k, v in raw_data.items():
        if k in drop_keys:
            continue
        if isinstance(v, (bool, int, float)) or v is None:
            out[k] = v
        elif isinstance(v, str):
            out[k] = v[:400]
        elif isinstance(v, list):
            if k in source_list_keys and any(isinstance(x, dict) and (x.get("url") or x.get("href")) for x in v[:5]):
                compact_rows: list[Any] = []
                for row in v[:20]:
                    if isinstance(row, dict):
                        compact_rows.append({
                            fk: (row[fk][:240] if isinstance(row[fk], str) else row[fk])
                            for fk in source_item_fields
                            if fk in row
                        })
                    else:
                        compact_rows.append(row)
                out[k] = compact_rows
            else:
                out[k] = v[:12] if len(v) <= 12 else {"count": len(v), "sample": v[:4]}
        elif isinstance(v, dict):
            if k == "card":
                # Preserve structured weather/UI card payloads intact (bounded keys).
                out[k] = dict(v)
                continue
            sub: dict[str, Any] = {}
            for sk, sv in list(v.items())[:16]:
                if sk in drop_keys:
                    continue
                if isinstance(sv, (bool, int, float)) or sv is None:
                    sub[sk] = sv
                elif isinstance(sv, str):
                    sub[sk] = sv[:240]
                elif isinstance(sv, (list, dict)):
                    sub[sk] = f"<{type(sv).__name__}:{len(sv)}>"
            out[k] = sub
    return out


CONSECUTIVE_IDENTICAL_CALL_LIMIT = 2
_REPEATABLE_CALL_RE = re.compile(r"(?:wait|poll|sleep|scroll|press_key|next_page|tree_page)")


@dataclass
class TurnStrategyMonitor:
    """Bounded per-turn execution pattern, focus, completion, and frame-dedup tracker."""

    capabilities: list[str] = field(default_factory=list)
    full_screen_captures: int = 0
    ocr_calls: int = 0
    hover_calls: int = 0
    successful_hover_previews: int = 0
    inspect_region_calls: int = 0
    nav_cycles: int = 0
    consecutive_unchanged: int = 0
    visual_images_sent: int = 0
    deduplicated_images: int = 0
    sent_frame_signatures: set[str] = field(default_factory=set)
    artifacts_created: list[str] = field(default_factory=list)
    opened_targets: list[str] = field(default_factory=list)
    verified_outcomes: list[str] = field(default_factory=list)
    plan_steps: list[dict[str, str]] = field(default_factory=list)
    hypotheses: list[dict[str, str]] = field(default_factory=list)
    failed_call_counts: dict[tuple[str, str], int] = field(default_factory=dict)
    unresolved_failures: list[dict[str, str]] = field(default_factory=list)
    unverified_mutations: list[str] = field(default_factory=list)
    repeated_input_counts: dict[tuple[str, str], int] = field(default_factory=dict)
    # Circuit breaker for ineffective identical inputs: signatures held until a fresh observation.
    blocked_inputs: dict[tuple[str, str], int] = field(default_factory=dict)
    breaker_trips: int = 0
    # Loop guard for every provider: the same call with the same arguments, back to back.
    last_call_signature: tuple[str, str] = ("", "")
    consecutive_identical_calls: int = 0
    _opened_in_background_target: str = ""
    _nudged: set[str] = field(default_factory=set)
    _guided: set[str] = field(default_factory=set)

    def reset(self) -> None:
        self.capabilities.clear()
        self.full_screen_captures = 0
        self.ocr_calls = 0
        self.hover_calls = 0
        self.successful_hover_previews = 0
        self.inspect_region_calls = 0
        self.nav_cycles = 0
        self.consecutive_unchanged = 0
        self.visual_images_sent = 0
        self.deduplicated_images = 0
        self.sent_frame_signatures.clear()
        self.artifacts_created.clear()
        self.opened_targets.clear()
        self.verified_outcomes.clear()
        self.plan_steps.clear()
        self.hypotheses.clear()
        self.failed_call_counts.clear()
        self.unresolved_failures.clear()
        self.unverified_mutations.clear()
        self.repeated_input_counts.clear()
        self.blocked_inputs.clear()
        self.breaker_trips = 0
        self.last_call_signature = ("", "")
        self.consecutive_identical_calls = 0
        self._opened_in_background_target = ""
        self._nudged.clear()
        self._guided.clear()

    def with_guide(self, capability: str, note: str) -> str:
        """Add the working rules of the field this call opens (once per turn) to the trusted note."""
        from .domain_guides import guides_for
        return "\n".join(x for x in (note, guides_for(str(capability or ""), self._guided)) if x)

    def update_plan(
        self,
        steps: list[dict[str, Any]] | None = None,
        hypotheses: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        """Record adaptive working plan steps and tested/ruled-out hypotheses for the active turn."""
        if isinstance(steps, list):
            cleaned_steps: list[dict[str, str]] = []
            for item in steps[:12]:
                if not isinstance(item, dict):
                    continue
                title = str(item.get("step") or item.get("title") or "").strip()[:160]
                status = str(item.get("status") or "pending").strip().lower()
                if status not in ("pending", "in_progress", "completed", "blocked", "skipped"):
                    status = "pending"
                if title:
                    entry = {"step": title, "status": status}
                    verifier = str(item.get("verify_with") or "").strip()
                    if re.fullmatch(r"[a-z][a-z0-9_]*[.][a-z][a-z0-9_]*", verifier) and len(verifier) <= 96:
                        entry["verify_with"] = verifier
                    cleaned_steps.append(entry)
            self.plan_steps = cleaned_steps
        if isinstance(hypotheses, list):
            cleaned_hyps: list[dict[str, str]] = []
            for item in hypotheses[:8]:
                if not isinstance(item, dict):
                    continue
                hyp = str(item.get("hypothesis") or item.get("text") or "").strip()[:180]
                status = str(item.get("status") or "testing").strip().lower()
                if status not in ("testing", "confirmed", "ruled_out"):
                    status = "testing"
                evidence = str(item.get("evidence") or "").strip()[:160]
                if hyp:
                    cleaned_hyps.append({"hypothesis": hyp, "status": status, "evidence": evidence})
            self.hypotheses = cleaned_hyps
        return {
            "steps": list(self.plan_steps),
            "hypotheses": list(self.hypotheses),
            "pending_count": sum(1 for s in self.plan_steps if s["status"] in ("pending", "in_progress")),
            "blocked_count": sum(1 for s in self.plan_steps if s["status"] == "blocked"),
        }

    def completion_audit(self) -> dict[str, Any]:
        """Task-level completion verification across Codex, ACP, and OpenAI API."""
        pending = [s["step"] for s in self.plan_steps if s["status"] in ("pending", "in_progress")]
        blocked = [s["step"] for s in self.plan_steps if s["status"] == "blocked"]
        unresolved = list(self.unresolved_failures)
        unverified = list(self.unverified_mutations)
        clean = not (blocked or unresolved or unverified)
        reasons: list[str] = []
        if blocked:
            reasons.append(f"Engellenen adımlar: {', '.join(blocked[:3])}")
        if unresolved:
            caps = ", ".join(dict.fromkeys(u["capability"] for u in unresolved[:4]))
            reasons.append(f"Çözümlenmemiş araç hatası: {caps}")
        if unverified:
            reasons.append(f"Bağımsız doğrulanamayan işlem: {', '.join(dict.fromkeys(unverified[:3]))}")
        if pending and not clean:
            reasons.append(f"Bekleyen plan adımı: {len(pending)}")
        return {
            "complete_cleanly": clean,
            "blocked_steps": blocked,
            "pending_steps": pending,
            "unresolved_failures": unresolved,
            "unverified_mutations": unverified,
            "note_tr": " · ".join(reasons),
        }

    def should_deduplicate_frame(self, capability: str, raw_data: dict[str, Any] | None) -> bool:
        """Avoid uploading an already delivered overview or an identical region twice."""
        if not isinstance(raw_data, dict):
            return False
        if capability == "desktop.capture_screen" and raw_data.get("frame_changed_vs_previous") is False:
            # Even if JPEG/PNG re-encoding shifted the byte hash slightly, a perceptually unchanged
            # frame for the same window after we already sent a visual image adds zero new info.
            if self.visual_images_sent > 0 and not raw_data.get("force_image"):
                self.deduplicated_images += 1
                return True
            sig = str(raw_data.get("frame_signature") or "").strip()
        elif capability == "desktop.inspect_region" and raw_data.get("crop_image_digest"):
            sig = "crop:" + str(raw_data["crop_image_digest"])
        else:
            return False
        if sig and sig in self.sent_frame_signatures:
            self.deduplicated_images += 1
            return True
        return False

    def record_sent_image(self, capability: str, raw_data: dict[str, Any] | None) -> None:
        self.visual_images_sent += 1
        if capability == "desktop.capture_screen" and isinstance(raw_data, dict):
            sig = str(raw_data.get("frame_signature") or "").strip()
            if sig:
                self.sent_frame_signatures.add(sig)
        if capability == "desktop.inspect_region" and isinstance(raw_data, dict) and raw_data.get("crop_image_digest"):
            self.sent_frame_signatures.add("crop:" + str(raw_data["crop_image_digest"]))

    @property
    def unfocused_target(self) -> str:
        return self._opened_in_background_target

    def should_compact_after_turn(self) -> bool:
        """Return True after heavy multi-step or visual turns so provider context stays lean."""
        return len(self.capabilities) >= 14 or self.visual_images_sent >= 5

    # Inputs that naturally repeat (list/page navigation, scrolling) get a much higher ceiling.
    _NAV_KEYS = frozenset({
        "up", "down", "left", "right", "arrowup", "arrowdown", "arrowleft", "arrowright",
        "pageup", "pagedown", "page_up", "page_down", "prior", "next", "tab", "shift+tab",
        "backspace", "delete", "del", "space", "ctrl+z", "ctrl+y", "ctrl+shift+z",
        "ctrl+plus", "ctrl+minus", "ctrl+equal", "ctrl+=", "ctrl+-", "plus", "minus",
    })
    _OBSERVATION_CAPS = frozenset({
        "desktop.capture_screen", "desktop.inspect_region", "desktop.get_app_state",
        "desktop.get_tree_page", "desktop.focused_window", "desktop.read_window_text",
    })
    REPEAT_LIMIT = 5
    REPEAT_LIMIT_NAV = 25

    def _repeat_limit(self, capability: str, params: dict[str, Any] | None) -> int:
        if capability in ("desktop.scroll", "desktop.hover"):
            return self.REPEAT_LIMIT_NAV
        if capability == "desktop.press_key":
            key = str((params or {}).get("key") or (params or {}).get("keys") or "").strip().lower().replace(" ", "")
            if key in self._NAV_KEYS:
                return self.REPEAT_LIMIT_NAV
        return self.REPEAT_LIMIT

    def _consecutive_identical_guard(self, cap: str, digest: str, read_only: bool) -> dict[str, Any] | None:
        """Refuse the third identical call in a row (same tool, same arguments, nothing in between).

        A repeated identical call cannot return new information or make new progress; it is the signature of a
        tool loop that burns rounds and tokens. Waiting/scrolling tools and physical desktop inputs (which have
        their own effect-based breaker) are exempt. Any different call re-arms the chain.
        """
        sig = (cap, digest)
        if not digest or sig != self.last_call_signature:
            self.last_call_signature = sig
            self.consecutive_identical_calls = 1
            return None
        self.consecutive_identical_calls += 1
        if (self.consecutive_identical_calls <= CONSECUTIVE_IDENTICAL_CALL_LIMIT
                or _REPEATABLE_CALL_RE.search(cap) or (cap.startswith("desktop.") and not read_only)):
            return None
        msg = (f"'{cap}' aynı argümanlarla art arda {self.consecutive_identical_calls}. kez istendi; çalıştırılmadı. "
               "Önceki sonucu kullan; hedef değişmediyse farklı bir yöntem dene ya da gerçek engeli bildir.")
        return {"ok": False, "verified": False, "not_executed": True, "repetition_blocked": True,
                "repeat_count": self.consecutive_identical_calls, "error": msg, "summary": msg}

    def preflight(
        self,
        capability: str,
        params: dict[str, Any] | None,
        *,
        arguments_digest: str,
        read_only: bool,
    ) -> dict[str, Any] | None:
        """Refuse an identical physical input that already succeeded too often without effect.

        The input is not sent. A fresh observation (capture/inspect/app state) re-arms one more attempt;
        twice the limit is a hard stop for the turn. Returns a tool result dict when blocked, else None.
        """
        cap = str(capability or "")
        chain_block = self._consecutive_identical_guard(cap, str(arguments_digest or ""), read_only)
        if chain_block is not None:
            return chain_block
        if read_only or not cap.startswith("desktop.") or not arguments_digest:
            return None
        sig = (cap, str(arguments_digest))
        count = self.repeated_input_counts.get(sig, 0)
        limit = self._repeat_limit(cap, params)
        if count < limit:
            return None
        allowance = self.blocked_inputs.get(sig, 0)
        if count < 2 * limit and allowance > 0:
            self.blocked_inputs[sig] = allowance - 1
            return None
        self.blocked_inputs[sig] = 0
        self.breaker_trips += 1
        hard = count >= 2 * limit
        msg = (
            f"Aynı girdi ('{cap}', aynı argümanlar) bu turda {count} kez başarıyla gönderildi ama görev ilerlemedi; "
            "bu deneme fiziksel olarak GÖNDERİLMEDİ. "
            + ("Bu girdi için tur sınırına ulaşıldı: farklı bir yöntem kullan veya gerçek durumu ve engeli kullanıcıya bildir."
               if hard else
               "Önce güncel durumu gözlemle (desktop_capture_screen / desktop_inspect_region / desktop_get_app_state); "
               "hedef değişmediyse odak/seçimi düzelt ya da menü, kısayol, desktop_set_value veya html ile tek seferde "
               "yapıştırma gibi farklı bir yönteme geç.")
        )
        return {
            "ok": False, "verified": False, "not_executed": True, "repetition_blocked": True,
            "repeat_count": count, "error": msg, "summary": msg,
        }

    def observe(
        self,
        capability: str,
        raw_data: dict[str, Any] | None = None,
        *,
        arguments_digest: str = "",
        read_only: bool = True,
    ) -> str:
        """Record a completed tool call and return an optional bounded reassessment note."""
        cap = str(capability or "").strip()
        data = raw_data if isinstance(raw_data, dict) else {}
        self.capabilities.append(cap)

        if cap == "task.update_plan":
            self.update_plan(data.get("steps"), data.get("hypotheses"))
            return ""

        if cap in self._OBSERVATION_CAPS and bool(data.get("ok", True)):
            # A fresh observation re-arms one more attempt for each input held by the breaker.
            for bsig in list(self.blocked_inputs):
                self.blocked_inputs[bsig] = 1
        if data.get("repetition_blocked"):
            return ""

        ok = bool(data.get("ok", True))
        if not ok:
            sig = (cap, str(arguments_digest or ""))
            self.failed_call_counts[sig] = self.failed_call_counts.get(sig, 0) + 1
            err_msg = str(data.get("error") or data.get("message") or data.get("summary") or "")[:180]
            self.unresolved_failures = [
                u for u in self.unresolved_failures if u.get("capability") != cap
            ][-7:] + [{"capability": cap, "error": err_msg}]
            if self.failed_call_counts[sig] >= 2:
                alts = [str(a) for a in (data.get("safe_alternatives") or []) if str(a) and str(a) != cap][:3]
                alt_txt = f" Güvenli alternatifler: {', '.join(alts)}." if alts else ""
                return (
                    f"[Tekrarlanan hata engeli: '{cap}' aynı parametrelerle {self.failed_call_counts[sig]}. kez başarısız oldu. "
                    f"Aynı çağrıyı tekrarlama; hipotezini revize et, farklı bir tanılama/alternatif araç dene "
                    f"veya gerçek engeli kullanıcıya dürüstçe raporla.{alt_txt}]"
                )
        else:
            # Successful execution clears unresolved failure for this capability (bounded recovery!),
            # AND fallback to browser/desktop tools recovers earlier web/browser search failures.
            if self.unresolved_failures:
                if cap in ("browser.navigate", "desktop.open_url", "desktop.capture_screen", "desktop.inspect_region", "web.read_page", "web.read_pages"):
                    self.unresolved_failures = [
                        u for u in self.unresolved_failures
                        if u.get("capability") != cap and not str(u.get("capability") or "").startswith(("web.", "browser."))
                    ]
                else:
                    self.unresolved_failures = [u for u in self.unresolved_failures if u.get("capability") != cap]
            _INTERMEDIATE_UI_CAPS = (
                "desktop.click", "desktop.double_click", "desktop.press_key", "desktop.scroll",
                "desktop.activate_window", "desktop.focus_app", "desktop.set_window_state",
                "desktop.open_url", "browser.navigate", "browser.click_element",
            )
            if not read_only:
                if data.get("verified") is False and cap not in self.unverified_mutations:
                    self.unverified_mutations.append(cap)
                elif data.get("verified") is True:
                    if cap in self.unverified_mutations:
                        self.unverified_mutations.remove(cap)
                    # A subsequent verified mutation reconciles earlier intermediate nav/click/key steps
                    self.unverified_mutations = [c for c in self.unverified_mutations if c not in _INTERMEDIATE_UI_CAPS]
            elif cap in ("desktop.capture_screen", "desktop.inspect_region", "browser.read_content", "browser.aria_snapshot", "browser.screenshot"):
                # Fresh visual/DOM inspection reconciles earlier intermediate UI navigation/click/key steps
                self.unverified_mutations = [c for c in self.unverified_mutations if c not in _INTERMEDIATE_UI_CAPS]

        # Track verifiable artifacts & opened targets for completion awareness and auditability
        if data.get("ok", True):
            if cap in (
                "files.write_text", "files.patch_text", "files.copy", "files.export_to_user_folder", "web.download_file",
                "office.create_document", "office.export_pdf", "office.create_spreadsheet", "office.create_presentation", "archive.create",
            ):
                for pk in ("created_path", "pdf_path", "absolute_path", "destination", "target_path", "path"):
                    pv = str(data.get(pk) or "").strip()
                    if pv and pv not in self.artifacts_created and len(self.artifacts_created) < 16:
                        self.artifacts_created.append(pv)
                        break
            elif cap in ("desktop.open_path", "desktop.open_url", "desktop.launch_app"):
                target_label = str(
                    data.get("target_app_id")
                    or (data.get("opened_window") or {}).get("app_id")
                    or data.get("app_id")
                    or data.get("target_path")
                    or data.get("url")
                    or ""
                ).strip()
                if target_label and target_label not in self.opened_targets and len(self.opened_targets) < 12:
                    self.opened_targets.append(target_label)
                if (data.get("opened_in_background") or
                        (cap == "desktop.launch_app" and data.get("window_verified") and data.get("window_focused") is False)):
                    self._opened_in_background_target = target_label or "açılan uygulama"
                elif data.get("focus_verified") or data.get("window_focused"):
                    self._opened_in_background_target = ""
            elif cap in ("desktop.focus_app", "desktop.activate_window", "desktop.focused_window"):
                focused = data.get("focused_window") or data.get("window") or {}
                target = str(data.get("app_id") or focused.get("app_id") or focused.get("wm_class") or "")
                if target and target.casefold().removesuffix(".desktop") == self._opened_in_background_target.casefold().removesuffix(".desktop"):
                    if cap == "desktop.focused_window" or data.get("focus_verified") or data.get("window_focused") or data.get("verified"):
                        self._opened_in_background_target = ""
            if data.get("verified") is True and len(self.verified_outcomes) < 16:
                s = str(data.get("summary") or "").strip()
                if len(s) > 140:  # mark the cut; the history card showed "…odaktak" otherwise
                    s = s[:139].rstrip() + "…"
                if s and s not in self.verified_outcomes:
                    self.verified_outcomes.append(s)

        if cap == "desktop.capture_screen":
            self.full_screen_captures += 1
        elif cap == "desktop.inspect_region":
            self.inspect_region_calls += 1
        elif cap == "desktop.hover":
            self.hover_calls += 1
            if data.get("ok", True) and data.get("hover_changed") is True:
                self.successful_hover_previews += 1

        ocr_backend = str(data.get("ocr_backend") or "").strip().lower()
        if ocr_backend and ocr_backend not in ("none", "skipped"):
            self.ocr_calls += 1

        change = data.get("frame_changed_vs_previous")
        if cap == "desktop.press_key" and "title_changed" in data:
            change = data["title_changed"]
        elif cap == "desktop.scroll" and "screen_changed" in data:
            change = data["screen_changed"]
        if isinstance(change, bool):
            if change is False:
                self.consecutive_unchanged += 1
            else:
                self.consecutive_unchanged = 0
        elif cap in ("desktop.click", "desktop.press_key", "desktop.scroll", "desktop.hover"):
            # Do not reset consecutive_unchanged until a visual observation proves change.
            pass

        # Detect repetitive open-view-back navigation cycles: click -> (capture|inspect) -> press_key
        if len(self.capabilities) >= 3:
            a, b, c = self.capabilities[-3], self.capabilities[-2], self.capabilities[-1]
            if a == "desktop.click" and b in ("desktop.capture_screen", "desktop.inspect_region") and c == "desktop.press_key":
                self.nav_cycles += 1

        # Detect unexpected browser/app hijacking caused by clicking an embedded link/splash area
        if ok and cap == "desktop.click":
            before_app = str(data.get("target_app") or data.get("expected_app") or "").casefold()
            after_fw = data.get("focused_window") if isinstance(data.get("focused_window"), dict) else {}
            after_app = str(after_fw.get("app_id") or after_fw.get("wm_class") or data.get("focused_app_id") or "").casefold()
            browsers = ("brave", "firefox", "chromium", "chrome", "vivaldi", "edge")
            if before_app and after_app and not any(b in before_app for b in browsers) and any(b in after_app for b in browsers):
                return (
                    f"[Yanlış tıklama koruması: '{before_app}' içindeki tıklama beklenmedik biçimde '{after_app}' "
                    "tarayıcısını öne getirdi (açılış ekranı/bağlantı tıklaması). Aynı bölgeye tekrar tıklama; "
                    "kullanıcının mevcut tarayıcı oturumuna dokunmadan hedef uygulamaya dön ve klavye kısayolu "
                    "(Esc/Enter) veya doğrulanmış farklı koordinat kullan.]"
                )

        # Successful but ineffective repetition: the same desktop input with identical arguments.
        if ok and not read_only and cap.startswith("desktop.") and arguments_digest:
            rsig = (cap, str(arguments_digest))
            count = self.repeated_input_counts[rsig] = self.repeated_input_counts.get(rsig, 0) + 1
            if count == 3 and "repeated_input" not in self._nudged:
                self._nudged.add("repeated_input")
                return (
                    f"[Tekrar engeli: '{cap}' aynı girdiyle {count}. kez gönderildi. Aynı diziyi yineleme; "
                    "önce güncel ekranı tek kez incele ve hedefin gerçekten değişip değişmediğini karşılaştır. "
                    "Değişmediyse yöntemi değiştir: odak/seçim kaybını düzelt, menü veya klavye kısayolu, "
                    "semantik eylem (desktop_perform_action/desktop_set_value) ya da biçimli içerik için "
                    "desktop_type_text içinde html alanıyla tek seferde yapıştırma kullan.]"
                )
            if count == 5 and "repeated_input_escalated" not in self._nudged:
                self._nudged.add("repeated_input_escalated")
                return (
                    f"[Tekrar sınırı: '{cap}' aynı girdiyle {count}. kez gönderildi. Bu yöntem ilerleme sağlamıyor; "
                    "farklı bir yönteme geç ya da elde edilen gerçek durumu ve engeli kullanıcıya dürüstçe bildir.]"
                )

        # 0. Background window opened after open_path/open_url/launch_app -> nudge to focus & verify
        if self._opened_in_background_target and "background_focus" not in self._nudged:
            focused_info = data.get("focused_window") if isinstance(data.get("focused_window"), dict) else {}
            focused_app = str(
                focused_info.get("app_id")
                or focused_info.get("wm_class")
                or data.get("focused_app_id")
                or ""
            ).casefold()
            if cap in ("desktop.open_path", "desktop.open_url", "desktop.launch_app") or (
                cap == "desktop.capture_screen" and ("yaver" in focused_app or self._opened_in_background_target)
            ):
                self._nudged.add("background_focus")
                target_name = self._opened_in_background_target
                return (
                    f"[Odak ve tamamlama notu: Hedef uygulama ({target_name}) arka planda kaldı. "
                    "Görevi yarım bırakıp kullanıcıdan ek komut istemeden önce `desktop_focus_app` veya "
                    "`desktop_activate_window` ile hedef pencereyi öne getir, odağı doğrula ve istenen "
                    "test/doğrulama adımlarını tamamla.]"
                )

        # 1. Repetitive open-view-back cycle without a working hover preview
        if self.nav_cycles >= 3 and self.successful_hover_previews == 0 and "nav_cycle" not in self._nudged:
            self._nudged.add("nav_cycle")
            return (
                "[Strateji yeniden değerlendirme: Art arda öğe aç–görüntüle–geri dön döngüsü tekrarlanıyor. "
                "Devam etmeden önce arayüzde daha ucuz bir kolaylık (ör. öğenin boş alanı yerine doğrudan "
                "avatar/simge/başlık bağlantısı üzerinde `desktop_hover`, arama kutusu, filtre, sıralama, "
                "klavye kısayolu veya doğrudan dosya/yapısal araç) olup olmadığını kontrol et; varsa stratejini "
                "değiştirip yalnız ölçütlere yaklaşan adayları ayrıntılı aç.]"
            )

        # 2. Excessive full-screen captures or OCR when lighter visual inspection suffices
        if (self.full_screen_captures >= 5 or self.ocr_calls >= 5) and "heavy_visual" not in self._nudged:
            self._nudged.add("heavy_visual")
            return (
                "[Kaynak verimliliği notu: Art arda çok sayıda tam ekran yakalama/OCR çalıştırıldı. "
                "Net okunabilen bölgelerde `desktop_inspect_region(run_ocr=false)` veya `desktop_hover` "
                "çok daha hızlı ve düşük kaynaklıdır; OCR'ı yalnızca küçük veya belirsiz değerler için etkinleştir.]"
            )

        # 3. Repeated unchanged frames
        if self.consecutive_unchanged >= 2 and "stagnant_frame" not in self._nudged:
            self._nudged.add("stagnant_frame")
            return (
                "[Gözlem notu: Ekran içeriği önceki kareyle aynı kaldı. Aynı adımı yinelemek yerine "
                "tıklama/odak hedefini, sayfa yüklenmesini veya alternatif bir etkileşimi gözden geçir.]"
            )

        return ""
