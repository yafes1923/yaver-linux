"""Runtime adapters sharing Yaver Core tool execution and Qt approval events."""
from __future__ import annotations

import threading
import time
from dataclasses import replace
from typing import Any, Callable

from PySide6.QtCore import QObject, Qt, Signal

from ..security import Mode
from .codex_runtime import build_base_instructions, build_developer_instructions, build_turn_policy_context
from .yaver_core_mcp import YaverCoreMcpServer
from .runtime import (
    AgentRuntime,
    PendingToolApproval,
    RuntimeToolRecord,
    RuntimeTurnRequest,
    collect_runtime_images,
    collect_runtime_sources,
)


class _ToolRuntimeQtBridge(QObject):
    """Qt signal bridge marshaling MCP worker callbacks onto the GUI thread safely."""

    statusChanged = Signal(str)
    approvalRequired = Signal(object)  # PendingToolApproval
    approvalResolved = Signal(str, bool, str)
    toolExecuted = Signal(object)  # RuntimeToolRecord
    sourcesUpdated = Signal(list)
    _approvalQueued = Signal(object)
    _approvalDoneQueued = Signal(str, bool, str)
    _toolQueued = Signal(object, int)
    _statusQueued = Signal(str)


_DEFERRED_GUIDANCE = (
    "Ek yetenekleri yaver_discover_tools ile keşfet ve yaver_call_deferred_tool ile çağır. "
    "Kategori veya araç adına göre ara; şema doğrulaması ve onaylar Yaver'de uygulanır."
)


class YaverToolRuntime(AgentRuntime):
    """Shared Yaver Core turn, approval and tool-result lifecycle."""

    def __init__(
        self,
        provider,
        agent_service,
        *,
        on_operation_log: Callable[[str, str], None] | None = None,
    ) -> None:
        self._provider = provider
        self._agent = agent_service
        self._on_operation_log = on_operation_log
        self.events = _ToolRuntimeQtBridge()
        self._lock = threading.RLock()
        self._active = False
        self._turn_token = 0
        self._active_conversation_id = ""
        self._active_mode = Mode.ADVICE
        self._turn_sources: list[dict[str, str]] = []
        self._turn_images: list[dict[str, Any]] = []
        self._turn_files: list[str] = []
        self._seen_urls: set[str] = set()
        self._seen_images: set[str] = set()
        self._seen_image_source_urls: set[str] = set()
        self._seen_files: set[str] = set()
        self._turn_started_mono: float = 0.0
        self._active_turn_query: str = ""
        self._active_turn_model: str = ""
        self._active_provider_name: str = "antigravity_acp"
        self._active_applied_lesson_ids: list[str] = []
        self._active_applied_skill_slugs: list[str] = []

        self.events._approvalQueued.connect(self._emit_approval_on_gui, Qt.ConnectionType.QueuedConnection)
        self.events._approvalDoneQueued.connect(self._emit_approval_done_on_gui, Qt.ConnectionType.QueuedConnection)
        self.events._toolQueued.connect(self._emit_tool_on_gui, Qt.ConnectionType.QueuedConnection)
        self.events._statusQueued.connect(self._emit_status_on_gui, Qt.ConnectionType.QueuedConnection)

        self.mcp = YaverCoreMcpServer(
            agent_service,
            on_approval_required=lambda ap: self.events._approvalQueued.emit(ap),
            on_approval_resolved=lambda aid, ok, msg: self.events._approvalDoneQueued.emit(aid, ok, msg),
            on_tool_executed=self._on_mcp_tool_executed,
            on_status_changed=lambda msg: self.events._statusQueued.emit(msg),
            on_operation_log=on_operation_log,
        )
        self.bind_provider(provider)
        self.motor = None  # the control engine in front of a provider that lives on this thread (motor/host.py)

    def _on_mcp_tool_executed(self, rec: RuntimeToolRecord) -> None:
        # Harvest verified sources/images/files synchronously BEFORE tool call returns to ACP/OpenAI
        # so turn_sources is guaranteed ready even if provider.completed arrives before QueuedConnection.
        raw = rec.data if isinstance(rec.data, dict) else {}
        with self._lock:
            if self._turn_token > 0 and not self._active:
                return
            tok = self._turn_token
            collect_runtime_sources(self._turn_sources, self._seen_urls, raw, rec.capability)
            collect_runtime_images(
                self._turn_images,
                self._seen_images,
                self._seen_image_source_urls,
                raw.get("images"),
            )
            if rec.ok and rec.capability in (
                "office.export_pdf", "office.create_document", "office.create_spreadsheet", "office.create_presentation",
                "files.write_text", "files.patch_text", "files.export_to_user_folder", "web.download_file", "convert.files", "documents.combine_pdf",
                "video.render_timeline", "video.render_motion_graphic", "video.tts_export", "video.record_screen",
                "media.generate_image", "media.edit_image", "media.transfer_image",
            ):
                for pk in ("pdf_path", "created_path", "absolute_path", "last_file", "path", "output_path", "destination", "file_path", "exported_path"):
                    pv = str(raw.get(pk) or "").strip()
                    if pv and pv not in self._seen_files:
                        self._seen_files.add(pv)
                        self._turn_files.append(pv)
                        break
        self.events._toolQueued.emit(rec, tok)

    def bind_provider(self, provider) -> None:
        self._provider = provider

    @property
    def active(self) -> bool:
        with self._lock:
            if self._active:
                return True
        return bool(self.mcp.pending_approvals)  # never asked with this lock held: the gate reports back to this object

    @property
    def turn_sources(self) -> list[dict[str, str]]:
        with self._lock:
            return list(self._turn_sources)

    @property
    def turn_images(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._turn_images)

    @property
    def turn_files(self) -> list[str]:
        with self._lock:
            return list(self._turn_files)

    @property
    def turn_records(self) -> list[RuntimeToolRecord]:
        return self.mcp.turn_records

    @property
    def _strategy_monitor(self):
        return self.mcp.strategy_monitor

    @property
    def turn_verified_actions(self) -> list[dict[str, Any]]:
        return self.mcp.turn_verified_actions

    def completion_audit(self) -> dict[str, Any]:
        return self.mcp._strategy_monitor.completion_audit()

    def is_read_only_tool(self, tool_name: str) -> bool:
        return self.mcp.is_read_only_tool(tool_name)

    @property
    def turn_active_target(self) -> dict[str, Any]:
        return self.mcp.turn_active_target

    def clear_turn_telemetry(self) -> None:
        with self._lock:
            self._turn_sources.clear()
            self._turn_images.clear()
            self._turn_files.clear()
            self._seen_urls.clear()
            self._seen_images.clear()
            self._seen_image_source_urls.clear()
            self._seen_files.clear()
        self.mcp.clear_turn_records()
        if hasattr(self.mcp, "_strategy_monitor") and self.mcp._strategy_monitor is not None:
            self.mcp._strategy_monitor.reset()

    @property
    def pending_approvals(self) -> list[PendingToolApproval]:
        return self.mcp.pending_approvals

    def start_turn(self, request: RuntimeTurnRequest) -> bool:
        if not self.supports_native_tools or self._provider is None:
            return False
        if not getattr(self._provider, "ready", False) or not getattr(self._provider, "authenticated", False):
            return False
        if getattr(self._provider, "busy", False):
            return False

        with self._lock:
            self._turn_token += 1
            self._active = True
            self._active_mode = request.mode
            self._active_conversation_id = request.conversation_id
            self._turn_started_mono = time.monotonic()
            from ..learning.turkish_nlp import strip_internal_prompt_context
            self._active_turn_query = (
                str(request.raw_user_query or "").strip()
                or strip_internal_prompt_context(str(request.user_text or ""))
            )[:800]
            self._active_turn_model = str(request.model or "")[:80]
            self._active_turn_scope = request.scope
            self._active_applied_lesson_ids = []
            self._active_applied_skill_slugs = []
            self._turn_sources.clear()
            self._turn_images.clear()
            self._turn_files.clear()
            self._seen_urls.clear()
            self._seen_images.clear()
            self._seen_image_source_urls.clear()
            self._seen_files.clear()

        token = self.mcp.configure_turn(
            mode=request.mode,
            conversation_id=request.conversation_id,
            turn_id=request.turn_id,
            workspace_root=request.workspace_root or getattr(self._agent, "workspace_root", ""),
            allow_web_tools=request.allow_web_search,
            allow_browser_tools=request.allow_browser_tools,
            allow_dynamic_tools=request.allow_dynamic_tools,
            allow_screen_tools=request.allow_screen_tools,
            allow_approved_low_medium=request.allow_approved_low_medium,
            scope=request.scope,
            user_query=self._active_turn_query,
            provider_name=self._active_provider_name,
        )

        self._send_turn(request, token)
        return True

    def notify_turn_finished(
        self, status: str, *, records=None, query=None, duration_ms=None, usage_metrics=None
    ) -> dict | None:
        with self._lock:
            self._active = False

        learning_result = None
        if self._agent is not None and hasattr(self._agent, "learning_bridge"):
            try:
                learning_result = self._agent.learning_bridge.record_runtime_turn(
                    conversation_id=self._active_conversation_id,
                    status=status, provider=self._active_provider_name, model_id=self._active_turn_model,
                    mode="root" if self._active_mode == Mode.ROOT else "advice",
                    scope=getattr(self, "_active_turn_scope", "chat"),
                    query=query or self._active_turn_query,
                    records=list(self.mcp.turn_records if records is None else records),
                    registry=self._agent.registry,
                    lesson_ids=self._active_applied_lesson_ids, skill_slugs=self._active_applied_skill_slugs,
                    duration_ms=int(duration_ms) if duration_ms is not None else (
                        int(max(0, (time.monotonic() - self._turn_started_mono) * 1000))
                        if self._turn_started_mono > 0 else 0),
                    usage_metrics=usage_metrics,
                )
            except Exception as exc:
                if callable(self._on_operation_log):
                    try:
                        self._on_operation_log("ogrenme_hata", f"Öğrenme bölümü kaydedilemedi: {type(exc).__name__}: {exc}")
                    except Exception:
                        pass
        if self._agent is not None and hasattr(self._agent, "multi_agent"):
            try:
                self._agent.multi_agent.cancel_all("Sohbet turu sona erdi; alt ajan süreçleri temizlendi.")
            except Exception:
                pass
        self.mcp.cancel_active("Sohbet turu sona erdi; önceki MCP işlemlerinin yetkisi kapatıldı.")
        return learning_result

    def cancel_turn(self, reason: str = "") -> None:
        msg = str(reason or "").strip() or "İşlem kullanıcı tarafından iptal edildi."
        with self._lock:
            self._turn_token += 1
            self._active = False
        if self._agent is not None and hasattr(self._agent, "multi_agent"):
            try:
                self._agent.multi_agent.cancel_all(msg)
            except Exception:
                pass
        self.mcp.cancel_active(msg)
        if self.motor is not None and self.motor.cancel():
            return
        if self._provider is not None and getattr(self._provider, "busy", False):
            self._provider.cancel()

    def approve_pending(self, approval_id: str = "") -> bool:
        return self.mcp.approve_pending(approval_id)

    def reject_pending(self, approval_id: str = "", reason: str = "") -> bool:
        return self.mcp.reject_pending(approval_id, reason=reason)

    def on_mode_changed(self, mode: Mode) -> None:
        with self._lock:
            changed, self._active_mode = self._active_mode is not mode, mode
        self.mcp.on_mode_changed(mode)
        if changed and self.motor is not None:
            self.motor.cancel()

    def on_conversation_changed(self, conversation_id: str) -> None:
        with self._lock:
            self._active_conversation_id = str(conversation_id or "").strip()
            self._turn_token += 1
            self._active = False
            self._turn_sources.clear()
            self._seen_urls.clear()
        self.mcp.on_conversation_changed(conversation_id)
        self.mcp.clear_turn_records()
        if self.motor is not None:
            self.motor.cancel()

    def close(self) -> None:
        self.cancel_turn()
        self.mcp.close()

    def _touch_provider_activity(self, min_remaining: float = 420.0) -> None:
        prov = getattr(self, "_provider", None)
        touch = getattr(prov, "touch_activity", None)
        if callable(touch):
            try:
                touch(min_remaining)
            except Exception:
                pass

    def _emit_approval_on_gui(self, ap: PendingToolApproval) -> None:
        self._touch_provider_activity(600.0)
        self.events.statusChanged.emit(f"Onay bekleniyor: {ap.title_tr}")
        self.events.approvalRequired.emit(ap)

    def _emit_approval_done_on_gui(self, aid: str, ok: bool, msg: str) -> None:
        self._touch_provider_activity(420.0)
        self.events.approvalResolved.emit(aid, ok, msg)

    def _emit_status_on_gui(self, msg: str) -> None:
        self._touch_provider_activity(420.0)
        self.events.statusChanged.emit(msg)

    def _emit_tool_on_gui(self, rec: RuntimeToolRecord, tok: int = -1) -> None:
        self._touch_provider_activity(420.0)
        # Drop late queued tool signals belonging to an already-finished or previous turn
        raw = rec.data if isinstance(rec.data, dict) else {}
        with self._lock:
            if tok >= 0 and tok != self._turn_token:
                return
            if self._turn_token > 0 and not self._active:
                return
            collect_runtime_sources(self._turn_sources, self._seen_urls, raw, rec.capability)
            sources_copy = list(self._turn_sources)
        if sources_copy:
            self.events.sourcesUpdated.emit(sources_copy)
        self.events.toolExecuted.emit(rec)


class AntigravityAcpRuntime(YaverToolRuntime):
    """Expose Yaver Core to the sandboxed ACP client over authenticated loopback."""

    def bind_provider(self, provider) -> None:
        self._provider = provider
        if provider is not None and hasattr(provider, "set_mcp_server"):
            provider.set_mcp_server(self.mcp)

    def ensure_mcp_started(self) -> str:
        if not self.mcp.running:
            return self.mcp.start()
        return self.mcp.endpoint_url

    @property
    def supports_native_tools(self) -> bool:
        return bool(self._provider is not None and getattr(self._provider, "supports_mcp_bridge", False))

    def _send_turn(self, request: RuntimeTurnRequest, token: int) -> None:
        self._active_provider_name = "antigravity_acp"
        self.ensure_mcp_started()
        base_instr = build_base_instructions() + "\n" + _DEFERRED_GUIDANCE
        # Session-stable guidance (mode/workspace/privacy) is separated from the per-turn
        # developer context (screen frame metadata, address name, shared learning advisory) so the provider can send
        # the stable part once per ACP session and only the per-turn part every turn.
        stable_request = replace(request, developer_context="")
        dev_instr = (
            build_developer_instructions(stable_request).replace("`dynamicTools`", "`yaver_core` MCP")
            + "\nACP YALITIM KURALI: Dahili kabuk ve dosya düzenleme araçları Bubblewrap ile yalıtılmıştır; "
            "kullanıcının çalışma alanındaki tüm dosya okuma, yama (`files_patch_text`), yazma (`files_write_text`) "
            "ve sistem/araştırma işlemleri için YALNIZCA `yaver_core` MCP araçlarını kullan."
        )
        turn_ctx_parts: list[str] = []
        from .response_format import build_response_format_directive
        fmt_dir = build_response_format_directive(request.raw_user_query or request.user_text)
        if fmt_dir:
            turn_ctx_parts.append(fmt_dir)
        if request.developer_context and request.developer_context.strip():
            turn_ctx_parts.append(request.developer_context.strip())
        if self._agent is not None and hasattr(self._agent, "learning_bridge") and request.scope != "attachment":
            try:
                adv = self._agent.learning_bridge.build_per_turn_advisory_context(
                    provider="antigravity_acp",
                    user_query=request.raw_user_query or request.user_text,
                    conversation_id=request.conversation_id,
                )
                if adv.get("injected") and adv.get("turn_context_block"):
                    turn_ctx_parts.append(str(adv["turn_context_block"]))
                    self._active_applied_lesson_ids = list(adv.get("lesson_ids") or [])
                    self._active_applied_skill_slugs = list(adv.get("skill_slugs") or [])
            except Exception:
                pass

        def send() -> None:
            told = [left_note(self._agent, request), self.motor.missed(request.conversation_id) if self.motor else ""]
            self._provider.send(
                request.user_text,
                request.model,
                image_urls=list(request.image_urls),
                developer_instructions=dev_instr,
                mcp_turn_token=token,
                base_instructions=base_instr,
                turn_context="\n".join(p for p in (*turn_ctx_parts, *told) if p),
                **({"recovery_context": request.recovery_context} if request.recovery_context else {}),
            )

        from ..motor.pilot import left_note, pilot_for
        if (pilot := pilot_for(self, request, token)) is None:
            send()
            return
        if self.motor is None:
            from ..motor.host import Host
            self.motor = Host()
        self.motor.take(self._provider, pilot, request.model, send)



class OpenAIApiRuntime(YaverToolRuntime):
    """Expose the same gated capabilities through Chat Completions function calls."""

    @property
    def supports_native_tools(self) -> bool:
        return bool(getattr(self._provider, "supports_function_tools", False))

    def _send_turn(self, request: RuntimeTurnRequest, token: int) -> None:
        from ..motor.pilot import left_note, pilot_for
        self._active_provider_name = "openai_api"
        pilot = pilot_for(self, request, token)
        tools = self.mcp.function_tools()
        instructions = build_base_instructions() + "\n" + _DEFERRED_GUIDANCE
        stable_request = replace(request, developer_context="", allow_hosted_web_search=False)
        developer = build_developer_instructions(stable_request).replace("`dynamicTools`", "Yaver araçları")
        turn_ctx_parts: list[str] = []
        from .response_format import build_response_format_directive
        fmt_dir = build_response_format_directive(request.raw_user_query or request.user_text)
        if fmt_dir:
            turn_ctx_parts.append(fmt_dir)
        if request.developer_context and request.developer_context.strip():
            turn_ctx_parts.append(request.developer_context.strip())
        if self._agent is not None and hasattr(self._agent, "learning_bridge") and request.scope != "attachment":
            try:
                adv = self._agent.learning_bridge.build_per_turn_advisory_context(
                    provider="openai_api",
                    user_query=request.raw_user_query or request.user_text,
                    conversation_id=request.conversation_id,
                )
                if adv.get("injected") and adv.get("turn_context_block"):
                    turn_ctx_parts.append(str(adv["turn_context_block"]))
                    self._active_applied_lesson_ids = list(adv.get("lesson_ids") or [])
                    self._active_applied_skill_slugs = list(adv.get("skill_slugs") or [])
            except Exception:
                pass
        if request.recovery_context:
            turn_ctx_parts.append(request.recovery_context)
        if pilot is None:
            turn_ctx_parts.append(left_note(self._agent, request))
        self._provider.send(
            request.user_text,
            request.model,
            image_urls=list(request.image_urls),
            reasoning_effort=request.reasoning_effort,
            instructions=f"{instructions}\n\n{developer}",
            turn_context="\n".join(part for part in turn_ctx_parts if part),
            tools=tools,
            tool_handler=lambda name, args: self.mcp.call_tool(name, args, turn_token=token),
            tool_is_readonly_fn=self.is_read_only_tool,
            pilot=pilot,
        )
