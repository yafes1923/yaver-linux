"""Qt presentation & lifecycle bridge for the Phase 4 Unified Agent Execution Foundation."""
from __future__ import annotations

from pathlib import Path
import os
import re
import threading
import time
from typing import Any

from PySide6.QtCore import QCoreApplication, QObject, Property, Qt, Signal, Slot, QThread

from ..security import Mode, PolicyError
from .control_presence import ControlPresence
from .app_install import AppInstallService
from .browser import BrowserAutomationService, evaluate_browser_backends
from .clipboard import SmartClipboardService
from .contracts import ActionPlanStep, CapabilitySpec, ExecutionOutcome, ExecutionPlan, ExecutionState, RiskLevel, StepResult, StepState, TrustBoundary
from .desktop_backend import DesktopBackendAdapter
from .desktop_control import DesktopControlService
from .documents import ArchiveAndDocumentService
from .executor import AgentExecutor, ExecutionHandle
from .files import FileOperationService
from .hybrid_loop import DesktopObserver, IndependentOutcomeVerifier, LoopTrace
from .interaction import DesktopInteractionService
from .kde_personalize import KdePersonalizationService
from .mcp_client import McpManager
from .media_control import MprisMediaService
from .observation import UnifiedObserver
from .operational_memory import OperationalMemoryStore
from .authorization import AuthorizationEngine, AuthorizationRequest, AuthorizationDecision
from .policy import PermissionGate
from .portal_input import WaylandPortalInputController
from .registry import CapabilityRegistry
from .system_admin import SystemAdminService
from .system_ops import SystemOpsService
from .step_journal import StepJournal
from .task_context import TaskContextStore
from .undo_keeper import UndoKeeper
from .task_history import register_task_history_capability
from .web_research import WebResearchToolService
from .workspace import WorkspaceAwarenessService
from . import format_programs


class AgentService(QObject):
    """Unified Qt service integrating Phase 4 execution, approvals, step progress, and TaskStore history."""

    changed = Signal()
    started = Signal(str, str)   # (plan_id, title_tr)
    finished = Signal(str, str)  # (plan_id, summary_text)
    _stepUpdated = Signal(object, object)
    _executionDone = Signal(object, object)
    _guiCallRequested = Signal(object)

    def __init__(
        self,
        runtime_dir: Path,
        *,
        task_store=None,
        window_bridge=None,
        portal_session=None,
        desktop_registry=None,
        package_service=None,
        reasoning_backend_factory=None,
        preferences_getter=None,
        search_broker=None,
        screen_start=None,
        screen_stop=None,
        screen_allowed=None,
        memory_service=None,
        workspace_root: Path | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.runtime_dir = Path(runtime_dir)
        self._memory_service = memory_service
        self.registry = CapabilityRegistry()
        self.auth_engine = AuthorizationEngine(db_path=self.runtime_dir / "authorization.sqlite3")
        self.gate = PermissionGate(self.registry)
        self.gate.auth_engine = self.auth_engine
        self.gate.conversation_id_getter = lambda: getattr(self, "_active_conversation_id", "")
        self.auth_engine.automation_steps = lambda task_id: list((self.automation.store.get_task(task_id) or {}).get("steps") or [])
        self.gate.target_reader = self.read_click_target
        self.files = FileOperationService(
            base_root=workspace_root,
            state_dir=self.runtime_dir,
            jarvis_workspace=self.runtime_dir.parent / "workspace",
        )
        self.gate._file_service = self.files
        self._guiCallRequested.connect(self._run_gui_call, Qt.ConnectionType.QueuedConnection)
        self.desktop = DesktopControlService(
            registry=desktop_registry,
            window_bridge=window_bridge,
            file_service=self.files,
            gui_invoke=self._invoke_on_gui,
            browser_profile_root=self.runtime_dir / "browser-view",
        )
        self.gate._desktop_service = self.desktop
        self.system_ops = SystemOpsService()
        self.system_admin = SystemAdminService(audit_dir=self.runtime_dir / "admin")
        self.gate._admin_service = self.system_admin
        self._preferences_getter = preferences_getter
        from .generated_app import GeneratedApplicationService
        self.generated_apps = GeneratedApplicationService(self.runtime_dir / "generated-apps", self.files)
        self.desktop.generated_apps = self.generated_apps
        from ..actions.screen_share import screen_session_available
        self.portal_input = WaylandPortalInputController(
            self, window_bridge=window_bridge, presence=screen_session_available,
            restore_store=getattr(portal_session, 'restore_store', None),
        )
        self.portal_input.changed.connect(self.changed)
        self.gate._desktop_control_authorized_fn = lambda: bool(self.portal_input.active and self._mode is Mode.ROOT)
        if portal_session is not None and hasattr(portal_session, "controlChanged"):
            portal_session.controlChanged.connect(self._on_portal_control_changed)
        self.interaction = DesktopInteractionService(
            portal_session=portal_session,
            portal_input=self.portal_input,
        )
        self.interaction.atspi.refuse_app = lambda app: self.desktop_backend.browser_tree_refusal(app)
        self.desktop_backend = DesktopBackendAdapter(
            atspi_bridge=self.interaction.atspi,
            window_bridge=window_bridge,
            portal_session=portal_session,
            portal_input=self.portal_input,
            idle_timeout_s=60.0,
            gui_invoke=self._invoke_on_gui,
            screen_start=screen_start,
            screen_stop=screen_stop,
            screen_allowed=screen_allowed,
            input_start=self.requestPortalInput,
            input_allowed=lambda: self._mode is Mode.ROOT,
            native_kwin=True,
        )
        self.portal_input.focused_target = self.desktop_backend.focused_target
        self.control_presence = ControlPresence(available=lambda: (
            os.environ.get("QT_QPA_PLATFORM", "") != "offscreen" and self.desktop_backend.native_windows))
        self.portal_input.presence_marker = self.control_presence
        self.desktop_backend._default_workspace_getter = lambda: str(self.effective_workspace)
        self.interaction.portal_action_handler = self.desktop_backend.portal_action
        self.desktop.desktop_backend = self.desktop_backend
        self.browser = BrowserAutomationService(
            allow_local_test=False,
            idle_timeout_s=30.0,
            workspace_root=workspace_root,
        )
        self.browser.default_workspace = self.runtime_dir.parent / "workspace"
        self.media = MprisMediaService()
        self.documents = ArchiveAndDocumentService(self.files, gui_invoke=self._invoke_on_gui)
        from .format_convert import FormatConversionService
        self.converter = FormatConversionService(self.files)
        self.app_install = AppInstallService(
            desktop_service=self.desktop,
            package_service=package_service,
            gui_invoke=self._invoke_on_gui,
            admin_service=self.system_admin,
        )
        self.kde_personalize = KdePersonalizationService(
            self.runtime_dir,
            close_jarvis_windows_fn=self.desktop.close_opened_windows,
            list_windows_fn=self.desktop_backend.list_windows,
        )
        self.clipboard = SmartClipboardService(gui_invoke=self._invoke_on_gui)
        self.workspace = WorkspaceAwarenessService(
            desktop_backend=self.desktop_backend,
            file_service=self.files,
        )
        self._controller_ref = None
        self.unified_observer = UnifiedObserver(
            desktop_backend=self.desktop_backend,
            atspi_bridge=self.interaction.atspi,
            browser_service=self.browser,
            system_ops=self.system_ops,
            portal_session=portal_session,
            portal_input=self.portal_input,
            media_service=self.media,
        )
        # Single canonical observer (UnifiedObserver) — eliminates duplicate DesktopObserver path
        self.observer = self.unified_observer
        self.desktop_backend.set_invalidation_callback(self.unified_observer.invalidate)
        self.portal_input.changed.connect(lambda: self.unified_observer.invalidate("portal_input_changed"))
        if portal_session is not None and hasattr(portal_session, "changed"):
            portal_session.changed.connect(lambda: self.unified_observer.invalidate("portal_session_changed"))
        self.verifier = IndependentOutcomeVerifier()
        self.operational_memory = OperationalMemoryStore(self.runtime_dir / "operational-memory.db")
        # Phase 6: Provider-Agnostic Autonomous Learning & Controlled Self-Improvement Engine
        from ..learning import (
            AutonomousResearchService,
            ControlledProposalManager,
            DesktopMethodProfiler,
            GuardianBehaviorProfiler,
            LearningDistiller,
            LearningStore,
            SharedLearningRuntimeBridge,
            SkillCompiler,
        )
        _profile_root = self.runtime_dir.parent if self.runtime_dir.name == "agent" else self.runtime_dir
        self.learning_store = LearningStore(_profile_root / "learning" / "learning.sqlite3")
        # Idempotent one-time read-only migration from legacy operational-memory.db (only on fresh empty DB!)
        try:
            _legacy_op_db = self.runtime_dir / "operational-memory.db"
            _sc = self.learning_store.summary_counts()
            if (
                _legacy_op_db.is_file()
                and _sc.get("episodes_total", 0) == 0
                and _sc.get("lessons_active", 0) == 0
                and _sc.get("lessons_archived", 0) == 0
            ):
                self.learning_store.migrate_from_operational_memory_db(_legacy_op_db)
        except Exception:
            pass
        from ..learning.maintenance import LearningMaintenanceEngine
        self.learning_maintenance = LearningMaintenanceEngine(self.learning_store)
        self.learning_skills = SkillCompiler(self.learning_store)
        self.desktop_profiler = DesktopMethodProfiler(self.learning_store)
        self.guardian_profiler = GuardianBehaviorProfiler(self.learning_store)
        self.learning_proposals = ControlledProposalManager(self.learning_store)
        self.learning_researcher = AutonomousResearchService(
            self.learning_store,
            proposals=self.learning_proposals,
        )
        self.learning_distiller = LearningDistiller(self.learning_store)
        self.learning_bridge = SharedLearningRuntimeBridge(
            self.learning_store,
            distiller=self.learning_distiller,
            skills=self.learning_skills,
            desktop_profiler=self.desktop_profiler,
        )
        self.task_context = TaskContextStore(self.runtime_dir / "task-context.db")
        self.step_journal = StepJournal(self.task_context)
        self.step_journal.recover()
        self.undo_keeper = UndoKeeper(self.runtime_dir.parent if self.runtime_dir.name == "agent" else self.runtime_dir, self.files.resolve_safe_path)
        try:
            self.undo_keeper.settle()
        except Exception as exc:  # an unreadable record must not keep Yaver from starting
            self.task_context._record_error("undo_keeper_settle", exc)
        # Wire cooperative desktop recovery & recovery-context persistence cleanly
        self.desktop_backend._desktop_control = self.desktop
        self.desktop_backend._task_context_store = self.task_context
        self.desktop_backend._conversation_id_getter = lambda: self._active_conversation_id
        self.desktop.task_context_store = self.task_context
        self.desktop.conversation_id_getter = lambda: self._active_conversation_id
        self.web_research = WebResearchToolService(
            search_broker=search_broker,
            preferences_getter=preferences_getter,
            task_context_store=self.task_context,
            conversation_id_getter=lambda: self._active_conversation_id,
            research_cache_path=self.runtime_dir.parent / "research-cache.sqlite3",
        )
        from .video_studio import VideoStudioService
        self.video_studio = VideoStudioService(
            workspace_root_fn=lambda: self._workspace_root,
            default_workspace=self.runtime_dir.parent / "workspace",
            screen_share_getter=lambda: portal_session,
            tts_model_getter=lambda: str((preferences_getter() if callable(preferences_getter) else {}).get("ttsModel", "") or ""),
            stt_model_getter=lambda: str((preferences_getter() if callable(preferences_getter) else {}).get("sttModel", "") or ""),
            preferences_getter=preferences_getter,
            file_service=self.files,
        )
        from .media_generation import MediaGenerationService
        from .multi_agent import MultiAgentOrchestrator, SharedResourceBudget
        self.resource_budget = SharedResourceBudget(
            max_concurrent_subagents=2,
            max_concurrent_image_workers=3,
            max_total_workers=4,
        )
        self.media_generation = MediaGenerationService(
            workspace_root_getter=lambda: Path(self._workspace_root) if self._workspace_root else (self.runtime_dir.parent / "workspace"),
            preferences_getter=preferences_getter,
        )
        self.media_generation.resource_budget = self.resource_budget
        self.media_generation._file_service = self.files
        self.multi_agent = MultiAgentOrchestrator(self, budget=self.resource_budget)
        from .guardian import GuardianService
        from .automation import AutomationService
        auto_dir = (
            Path(task_store.path).parent
            if getattr(task_store, "path", None)
            else self.runtime_dir
        )
        self.guardian = GuardianService(auto_dir)
        self.files.threat_feeds = lambda: getattr(self.guardian, "feed_manager", None)
        self.guardian.bind_learning_profiler(self.guardian_profiler)
        self.guardian.bind_privileged_smart_inspector(
            lambda: self.system_ops.inspect_privileged_hardware_info(target="smart_nvme")
        )
        from .automation_summary import summarizer
        self.automation = AutomationService(
            auto_dir,
            ai_summarizer=summarizer(self.runtime_dir.parent) if preferences_getter else None,
            notification_preferences=preferences_getter,
            agent_service=self,
            guardian_service=self.guardian,
        )
        self.mcp = McpManager(self.registry, config_path=self.runtime_dir / "mcp-servers.json")
        self._mcp_status = ""
        self._last_loop_trace: dict[str, Any] = {}
        self._reasoning_backend_factory = reasoning_backend_factory

        # Register all Phase 4 capabilities into the single unified registry
        self.files.register_capabilities(self.registry)
        self.registry.register(CapabilitySpec(
            name="files.list_changes", title_tr="Yaver'in son değişiklikleri", category="files", risk=RiskLevel.READ_ONLY,
            description_tr="Yaver'in son değişikliklerini ve her birini geri alan araç çağrısını (undo_with) listeler; \"geri al\" isteğinde önce bunu oku.",
            input_schema={"type": "object", "properties": {"limit": {"type": "integer", "minimum": 1, "maximum": 50}}, "additionalProperties": False},
            handler=lambda p, ctx, h: self.undo_keeper.changes(int(p.get("limit") or 15)), read_only=True, idempotent=True, source="files",
        ))
        self.web_research.register_capabilities(self.registry)
        self.desktop.register_capabilities(self.registry)
        self.desktop_backend.register_capabilities(self.registry, file_service=self.files)
        self.system_ops.register_capabilities(self.registry, file_service=self.files)
        self.system_admin.register_capabilities(self.registry)
        self._register_weather_capability()
        self.interaction.register_capabilities(self.registry)
        self.browser.register_capabilities(self.registry)
        self.media.register_capabilities(self.registry)
        from .quick_tasks import QuickTasks
        self.quick_tasks = QuickTasks(self.desktop, self.media)
        self.quick_tasks.register_capabilities(self.registry)
        self.video_studio.register_capabilities(self.registry)
        self.media_generation.register_capabilities(self.registry)
        self.multi_agent.register_capabilities(self.registry)
        self.automation.register_capabilities(self.registry)
        self.guardian.register_capabilities(self.registry)
        self.documents.register_capabilities(self.registry)
        self.converter.register_capabilities(self.registry)
        self.app_install.register_capabilities(self.registry)
        format_programs.register(self.registry, self.desktop)
        self.kde_personalize.register_capabilities(self.registry)
        self.clipboard.register_capabilities(self.registry)
        self.workspace.register_capabilities(self.registry)
        register_task_history_capability(self.registry, task_store_getter=lambda: self._task_store)
        self._register_memory_capabilities()
        self._register_jarvis_settings_capabilities()
        from ..doctor import register_doctor_capability
        register_doctor_capability(
            self.registry,
            controller_getter=lambda: self._controller_ref,
            agent_service=self,
        )

        self.executor = AgentExecutor(self.registry, self.gate, task_store=None)
        self._task_store = task_store

        self._mode = Mode.ADVICE
        self._plan: ExecutionPlan | None = None
        self._state = ExecutionState.READY
        self._status = ""
        self._busy = False
        self._awaiting_approval = False
        self._step_rows: list[dict[str, Any]] = []
        self._last_outcome: ExecutionOutcome | None = None
        self._last_adaptive_result: Any = None
        self.last_plan_step: tuple[str, str, dict] = ('', '', {})  # plan, capability and data behind the latest result
        self._session_context: dict[str, Any] = {}
        self._active_conversation_id: str = ""
        self._workspace_root = str(workspace_root.resolve()) if workspace_root else ""
        self._worker_thread: threading.Thread | None = None
        self._current_handle: ExecutionHandle | None = None
        self._runtime = None
        self._runtime_approval_id: str = ""
        self._runtime_approval_call_id = ""
        self._runtime_approval_persist = True
        self._approved_tool_plans: dict[str, ExecutionPlan] = {}

        self._stepUpdated.connect(self._on_step_updated)
        self._executionDone.connect(self._on_execution_done)

    def _notify_memory_mutated(self) -> None:
        ctrl = getattr(self, "_controller_ref", None)
        cb = getattr(ctrl, "mark_memory_mutated_in_turn", None) if ctrl is not None else None
        if callable(cb):
            try:
                self._invoke_on_gui(cb)
            except Exception:
                pass

    @staticmethod
    def _wait_memory_event(done: threading.Event, timeout_s: float = 3.0) -> bool:
        app = QCoreApplication.instance()
        if app is not None and QThread.currentThread() == app.thread():
            deadline = time.monotonic() + float(timeout_s)
            while not done.is_set() and time.monotonic() < deadline:
                app.processEvents()
                if not done.is_set():
                    time.sleep(0.01)
            return done.is_set()
        return done.wait(timeout_s)

    def _memory_fetch_all_notes(self) -> tuple[bool, str, list[dict[str, str]]]:
        """Synchronously read all active durable user memory notes via MemoryService worker."""
        mem = self._memory_service
        if mem is None or not getattr(mem, "ready", False):
            return False, "Kalıcı hafıza servisi hazır değil.", []
        if not getattr(mem, "enabled", False):
            return False, "Kalıcı hafıza ayarı kapalı.", []
        done = threading.Event()
        box: dict[str, Any] = {}

        def _submit():
            def _on_res(ident, payload):
                if ident == box.get("req_id"):
                    box["result"] = dict(payload or {})
                    done.set()
            mem.result.connect(_on_res)
            box["cb"] = _on_res
            req_id = mem.request({"op": "recall", "memoryQuery": ""})
            box["req_id"] = req_id
            if not req_id:
                mem.result.disconnect(_on_res)
                box["error"] = "Hafıza kuyruğu dolu."
                done.set()

        self._invoke_on_gui(_submit)
        finished = self._wait_memory_event(done, 3.0)

        def _detach():
            cb = box.get("cb")
            if cb is not None:
                try:
                    mem.result.disconnect(cb)
                except Exception:
                    pass

        self._invoke_on_gui(_detach)
        if not finished:
            return False, "Hafıza okuması zaman aşımına uğradı.", []
        res = box.get("result") or {}
        if box.get("error") or res.get("error"):
            return False, str(box.get("error") or res.get("error")), []
        rows = list(res.get("profile") or res.get("memories") or [])
        compact = [
            {"id": str(r.get("id") or ""), "text": str(r.get("text") or ""), "updated": str(r.get("updated") or "")}
            for r in rows
            if str(r.get("id") or "").strip()
        ]
        return True, "", compact

    @staticmethod
    def _resolve_memory_target(
        notes: list[dict[str, str]],
        *,
        note_id: str = "",
        query: str = "",
    ) -> list[dict[str, str]]:
        """Resolve an existing memory note by exact ID, exact text, substring, or Turkish token overlap."""
        from ..memory_store import fold
        clean_id = str(note_id or "").strip()
        if clean_id:
            by_id = [n for n in notes if n["id"] == clean_id]
            if by_id:
                return by_id
            # Support short ID prefix (>= 8 hex chars) when unambiguous
            if len(clean_id) >= 8:
                pref = [n for n in notes if n["id"].startswith(clean_id)]
                if len(pref) == 1:
                    return pref
        clean_q = str(query or "").strip()
        if not clean_q:
            return []
        qf = fold(clean_q)
        exact = [n for n in notes if fold(n["text"]) == qf]
        if exact:
            return exact
        substr = [n for n in notes if qf in fold(n["text"])]
        if substr:
            return substr
        # Token overlap resolution for natural Turkish semantic references (e.g. "araba yakıt notu")
        _STOP = frozenset({
            "ben", "benim", "beni", "bana", "bu", "su", "o", "bir", "ve", "ile", "icin", "hakkinda",
            "ilgili", "not", "notu", "notum", "notumu", "notunu", "kayit", "kaydi", "kaydimi",
            "bilgi", "bilgiyi", "bilgisi", "bilgisini", "hafiza", "hafizamdan", "hafizadan",
            "eski", "onceki", "sil", "unut", "kaldir", "guncelle", "duzelt", "degistir",
        })
        raw_toks = [t for t in re.findall(r"[a-z0-9_.-]+", qf) if len(t) >= 3 and t not in _STOP]
        stems: list[str] = []
        for t in raw_toks:
            stem = re.sub(r"(?:lari|leri|ndan|nden|inda|inde|siyla|siyle|yla|yle|dan|den|tan|ten|nin|nun|in|un|im|um|yi|yu|si|su|mi|mu)$", "", t)
            stems.append(stem if len(stem) >= 3 else t)
        if not stems:
            return []
        scored: list[tuple[int, dict[str, str]]] = []
        for n in notes:
            nf = fold(n["text"])
            hits = sum(1 for st in stems if st in nf)
            if hits > 0:
                scored.append((hits, n))
        if not scored:
            return []
        best = max(h for h, _ in scored)
        # Require strong overlap when query has multiple content tokens
        min_req = 1 if len(stems) <= 1 else max(2, (len(stems) + 1) // 2)
        if best < min_req and best < len(stems):
            # Fall back to single-token matches only if best == 1 and unambiguous
            if best == 1:
                top = [n for h, n in scored if h == best]
                return top
            return []
        return [n for h, n in scored if h == best]

    def _memory_save_note_tool(self, note: str, *, replace_note_id: str = "", cancel_event=None) -> dict[str, Any]:
        """Persist a verified durable user note into SQLite MemoryStore and wait for commit confirmation."""
        from ..memory_store import credential, is_trivial_note, strip_memory_command_fragments
        from ..memory_trust import scan_prompt_injection
        clean = strip_memory_command_fragments(" ".join(str(note or "").split()).strip())
        if len(clean) < 3 or len(clean) > 500:
            return {"ok": False, "verified": False, "persisted": False, "error": "Hafıza notu 3–500 karakter arasında olmalı.", "summary": "Hafıza notu uzunluk sınırı dışında; kaydedilmedi."}
        if credential(clean):
            return {"ok": False, "verified": False, "persisted": False, "error": "Parola, anahtar veya erişim belirteci içeren metin kalıcı hafızaya kaydedilmez.", "summary": "Gizli bilgi içerdiği için hafızaya kaydedilmedi."}
        from ..memory_store import unresolved_reference
        if unresolved_reference(clean):
            return {"ok": False, "verified": False, "persisted": False,
                    "error": ("Not önceki bir çıktıya atıf yapıyor ('bu tarz/böyle'); tek başına anlamsız kalır. Atıf yapılan "
                              "işin somut özelliklerini yazarak yeniden kaydet: ör. 'Rehber tercihi: renkli bölüm başlıkları, "
                              "eşit boyutlu farklı görseller, adım adım ayrıntılı anlatım…'."),
                    "summary": "Bağlamsız atıf içeren not kaydedilmedi; somut özelliklerle yeniden kaydedilmeli."}
        if is_trivial_note(clean):
            return {"ok": False, "verified": False, "persisted": False, "error": "Selamlaşma veya sıradan ifadeler kalıcı hafıza notu olarak kaydedilmez.", "summary": "Sıradan ifade kalıcı hafızaya kaydedilmedi."}
        if scan_prompt_injection(clean).should_quarantine:
            return {"ok": False, "verified": False, "persisted": False, "error": "Güvenlik politikası veya komut enjeksiyonu içeren metin kalıcı hafızaya kaydedilmez.", "summary": "Güvenlik denetimi nedeniyle hafızaya kaydedilmedi."}
        mem = self._memory_service
        if mem is None or not getattr(mem, "ready", False):
            return {"ok": False, "verified": False, "persisted": False, "error": "Kalıcı hafıza servisi hazır değil.", "summary": "Hafıza veritabanı hazır olmadığı için kaydedilemedi."}
        if not getattr(mem, "enabled", False):
            return {"ok": False, "verified": False, "persisted": False, "error": "Kalıcı hafıza ayarı kapalı.", "summary": "Kalıcı hafıza kapalı olduğu için kaydedilmedi."}

        done = threading.Event()
        box: dict[str, Any] = {}
        target_id = str(replace_note_id or "").strip()

        def _submit():
            def _on_res(ident, payload):
                if ident == box.get("req_id"):
                    box["result"] = dict(payload or {})
                    done.set()
            mem.result.connect(_on_res)
            box["cb"] = _on_res
            req_id = mem.request({"op": "save_memory", "text": clean, "id": target_id})
            box["req_id"] = req_id
            if not req_id:
                mem.result.disconnect(_on_res)
                box["error"] = "Hafıza kuyruğu dolu."
                done.set()

        self._invoke_on_gui(_submit)
        finished = self._wait_memory_event(done, 3.0)
        def _detach():
            cb = box.get("cb")
            if cb is not None:
                try:
                    mem.result.disconnect(cb)
                except Exception:
                    pass
        self._invoke_on_gui(_detach)
        if not finished:
            return {"ok": False, "verified": False, "persisted": False, "error": "Hafıza yazımı zaman aşımına uğradı.", "summary": "Kalıcı hafıza kaydı doğrulanamadı (zaman aşımı)."}
        res = box.get("result") or {}
        if box.get("error") or res.get("error"):
            err = str(box.get("error") or res.get("error"))
            return {"ok": False, "verified": False, "persisted": False, "error": err, "summary": f"Hafıza kaydı başarısız: {err}"}
        note_id = str(res.get("id") or "")
        rows_after = list(res.get("memories") or [])
        persisted = bool(note_id) and any(str(r.get("id") or "") == note_id for r in rows_after)
        if persisted:
            self._notify_memory_mutated()
        return {
            "ok": persisted,
            "verified": persisted,
            "persisted": persisted,
            "note_id": note_id,
            "text": clean,
            "replaced_existing": bool(target_id),
            "summary": f"Kalıcı hafızaya kaydedildi ve SQLite üzerinde doğrulandı (kimlik: {note_id}): {clean}" if persisted else "Hafıza kaydı doğrulanamadı.",
        }

    def _memory_update_note_tool(
        self,
        *,
        new_text: str,
        note_id: str = "",
        match_query: str = "",
        cancel_event=None,
    ) -> dict[str, Any]:
        """Update/correct an existing durable user memory note in SQLite, tombstoning the outdated text."""
        from ..memory_store import credential, is_trivial_note, strip_memory_command_fragments
        from ..memory_trust import scan_prompt_injection
        clean_new = strip_memory_command_fragments(" ".join(str(new_text or "").split()).strip())
        if len(clean_new) < 3 or len(clean_new) > 500:
            return {"ok": False, "verified": False, "error": "Güncellenecek hafıza metni 3–500 karakter arasında olmalı.", "summary": "Güncelleme metni geçersiz."}
        if credential(clean_new):
            return {"ok": False, "verified": False, "error": "Parola, anahtar veya erişim belirteci içeren metin kalıcı hafızaya kaydedilmez.", "summary": "Gizli bilgi içerdiği için güncellenmedi."}
        if is_trivial_note(clean_new):
            return {"ok": False, "verified": False, "error": "Sıradan ifadeler kalıcı hafıza notu olarak kaydedilmez.", "summary": "Sıradan ifade olduğu için güncellenmedi."}
        if scan_prompt_injection(clean_new).should_quarantine:
            return {"ok": False, "verified": False, "error": "Güvenlik denetimi nedeniyle bu metin kalıcı hafızaya yazılamaz.", "summary": "Güvenlik denetimi nedeniyle güncellenmedi."}

        ok_read, err_read, notes = self._memory_fetch_all_notes()
        if not ok_read:
            return {"ok": False, "verified": False, "error": err_read, "summary": err_read}
        matches = self._resolve_memory_target(notes, note_id=note_id, query=match_query)
        if not matches:
            return {
                "ok": False,
                "verified": False,
                "not_found": True,
                "available_notes": notes[:15],
                "error": "Güncellenecek mevcut hafıza kaydı bulunamadı.",
                "summary": "Eşleşen mevcut hafıza kaydı bulunamadı; güncelleme yapılmadı.",
            }
        if len(matches) > 1:
            return {
                "ok": False,
                "verified": False,
                "ambiguous": True,
                "candidates": matches[:10],
                "error": "Birden fazla hafıza kaydı eşleşiyor; hangisinin güncelleneceğini kullanıcıya sor.",
                "summary": f"{len(matches)} aday kayıt eşleşti; netleştirme gerekiyor.",
            }
        target = matches[0]
        saved = self._memory_save_note_tool(clean_new, replace_note_id=target["id"], cancel_event=cancel_event)
        if not saved.get("ok"):
            return saved
        return {
            "ok": True,
            "verified": True,
            "note_id": target["id"],
            "old_text": target["text"],
            "new_text": clean_new,
            "summary": f"Hafıza kaydı güncellendi ve SQLite üzerinde doğrulandı (kimlik: {target['id']}): '{target['text']}' → '{clean_new}'",
        }

    def _memory_delete_note_tool(
        self,
        *,
        note_id: str = "",
        query: str = "",
        cancel_event=None,
    ) -> dict[str, Any]:
        """Delete a single unambiguous user memory note in SQLite with tombstone anti-resurrection and verification."""
        from ..memory_store import fold
        clean_id = str(note_id or "").strip()
        clean_q = str(query or "").strip()
        if not clean_id and not clean_q:
            return {
                "ok": False,
                "verified": False,
                "error": "Silinecek tekil hafıza kaydı için note_id veya query belirtilmelidir.",
                "summary": "Silinecek hedef belirtilmedi; hiçbir kayıt silinmedi.",
            }
        # Refuse bulk deletion through single-note tool; require explicit user clarification/confirmation
        qf = fold(clean_q)
        if not clean_id and (
            qf in ("*", "all", "tumu", "hepsi", "hepsini", "butun", "tum notlar", "butun notlar", "tum hafiza", "butun hafiza")
            or bool(re.search(r"\b(?:tum|butun|hepsi|hepsini)\b", qf))
        ):
            return {
                "ok": False,
                "verified": False,
                "requires_bulk_confirmation": True,
                "error": "Toplu hafıza silme tekil araçla yürütülmez. Kullanıcıdan açık toplu onay veya tekil kayıt belirtmesini iste.",
                "summary": "Toplu silme engellendi; onay veya tekil not seçimi gerekiyor.",
            }

        ok_read, err_read, notes = self._memory_fetch_all_notes()
        if not ok_read:
            return {"ok": False, "verified": False, "error": err_read, "summary": err_read}
        matches = self._resolve_memory_target(notes, note_id=clean_id, query=clean_q)
        if not matches:
            return {
                "ok": False,
                "verified": False,
                "not_found": True,
                "available_notes": notes[:15],
                "error": "Bu ifadeyle eşleşen kayıtlı hafıza notu bulunamadı; hiçbir kayıt silinmedi.",
                "summary": "Eşleşen hafıza kaydı bulunamadı; silme yapılmadı.",
            }
        if len(matches) > 1:
            return {
                "ok": False,
                "verified": False,
                "ambiguous": True,
                "candidates": matches[:10],
                "error": "Birden fazla hafıza notu eşleşiyor; silmeden önce kullanıcıdan hangisini kastettiğini netleştirmesini iste.",
                "summary": f"{len(matches)} aday not eşleşti; silmeden önce netleştirme gerekiyor.",
            }

        target = matches[0]
        mem = self._memory_service
        done = threading.Event()
        box: dict[str, Any] = {}

        def _submit():
            def _on_res(ident, payload):
                if ident == box.get("req_id"):
                    box["result"] = dict(payload or {})
                    done.set()
            mem.result.connect(_on_res)
            box["cb"] = _on_res
            req_id = mem.request({"op": "delete_memory", "id": target["id"]})
            box["req_id"] = req_id
            if not req_id:
                mem.result.disconnect(_on_res)
                box["error"] = "Hafıza kuyruğu dolu."
                done.set()

        self._invoke_on_gui(_submit)
        finished = self._wait_memory_event(done, 3.0)

        def _detach():
            cb = box.get("cb")
            if cb is not None:
                try:
                    mem.result.disconnect(cb)
                except Exception:
                    pass

        self._invoke_on_gui(_detach)
        if not finished:
            return {"ok": False, "verified": False, "error": "Hafıza silme işlemi zaman aşımına uğradı.", "summary": "Silme işlemi doğrulanamadı (zaman aşımı)."}
        res = box.get("result") or {}
        if box.get("error") or res.get("error"):
            err = str(box.get("error") or res.get("error"))
            return {"ok": False, "verified": False, "error": err, "summary": f"Hafıza silme başarısız: {err}"}
        rows_after = list(res.get("memories") or [])
        still_present = any(str(r.get("id") or "") == target["id"] for r in rows_after)
        if still_present:
            return {"ok": False, "verified": False, "error": "Silinen kayıt veritabanında hâlâ görünüyor.", "summary": "Silme doğrulaması başarısız oldu."}
        self._notify_memory_mutated()
        return {
            "ok": True,
            "verified": True,
            "deleted_id": target["id"],
            "deleted_text": target["text"],
            "remaining_count": len(rows_after),
            "summary": f"Hafıza kaydı kalıcı olarak silindi ve SQLite üzerinde doğrulandı (kimlik: {target['id']}): {target['text']}",
        }

    def _memory_list_notes_tool(self, *, query: str = "", cancel_event=None) -> dict[str, Any]:
        """Read current durable user memory notes from SQLite MemoryStore (read-only)."""
        mem = self._memory_service
        if mem is None or not getattr(mem, "ready", False):
            return {"ok": False, "verified": False, "notes": [], "error": "Kalıcı hafıza servisi hazır değil.", "summary": "Hafıza veritabanı hazır değil."}
        if not getattr(mem, "enabled", False):
            return {"ok": True, "verified": True, "enabled": False, "notes": [], "summary": "Kalıcı hafıza kapalı; kayıtlı not okunmadı."}
        ok_read, err_read, compact = self._memory_fetch_all_notes()
        if not ok_read:
            return {"ok": False, "verified": False, "notes": [], "error": err_read, "summary": err_read}
        q = str(query or "").strip()[:120]
        if q:
            compact = self._resolve_memory_target(compact, query=q)
        compact = compact[:30]
        lines = [f"Kayıtlı kalıcı hafıza notları ({len(compact)} kayıt):"] + [f"• [{r['id'][:10]}] {r['text']}" for r in compact[:20]]
        return {
            "ok": True,
            "verified": True,
            "enabled": True,
            "count": len(compact),
            "notes": compact,
            "summary": "\n".join(lines) if compact else "Kayıtlı kalıcı hafıza notu bulunamadı.",
        }

    def _register_memory_capabilities(self) -> None:
        from .contracts import CapabilitySpec
        self.registry.register(
            CapabilitySpec(
                name="memory.save_note",
                title_tr="Kalıcı hafıza notu kaydet ve SQLite yazımını doğrula",
                description_tr="Kullanıcının açıkça hatırlanmasını istediği bilgi/tercihi konuşma kalıplarından temizleyerek SQLite kalıcı hafızasına yazar, yinelemeyi önler ve doğrulama döndürür; parola/gizli bilgi kabul etmez.",
                category="memory",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["note"],
                    "properties": {
                        "note": {"type": "string", "minLength": 3, "maxLength": 500},
                        "replace_note_id": {"type": "string", "maxLength": 64},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._memory_save_note_tool(
                    str(p["note"]),
                    replace_note_id=str(p.get("replace_note_id", "")),
                    cancel_event=h.cancel_event,
                ),
                source="memory",
            ),
            replace=True,
        )
        self.registry.register(
            CapabilitySpec(
                name="memory.update_note",
                title_tr="Mevcut kalıcı hafıza notunu güncelle/düzelt",
                description_tr="Mevcut bir kalıcı hafıza kaydını kimlik (note_id) veya tekil eşleşen sorguyla (match_query) günceller, eski çelişkili metni geri dirilmeyecek şekilde işaretler ve SQLite üzerinde doğrular.",
                category="memory",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["new_text"],
                    "properties": {
                        "note_id": {"type": "string", "maxLength": 64},
                        "match_query": {"type": "string", "maxLength": 160},
                        "new_text": {"type": "string", "minLength": 3, "maxLength": 500},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._memory_update_note_tool(
                    new_text=str(p["new_text"]),
                    note_id=str(p.get("note_id", "")),
                    match_query=str(p.get("match_query", "")),
                    cancel_event=h.cancel_event,
                ),
                source="memory",
            ),
            replace=True,
        )
        self.registry.register(
            CapabilitySpec(
                name="memory.delete_note",
                title_tr="Tekil kalıcı hafıza notunu sil ve doğrula",
                description_tr="Kullanıcının açıkça belirttiği tekil kalıcı hafıza kaydını kimlik (note_id) veya net eşleşen sorguyla (query) SQLite'tan siler, geçmişten geri dirilmesini engeller ve doğrular. Belirsiz çoklu eşleşmelerde veya toplu silmede silmez; netleştirme/onay ister.",
                category="memory",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=False,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "note_id": {"type": "string", "maxLength": 64},
                        "query": {"type": "string", "maxLength": 160},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._memory_delete_note_tool(
                    note_id=str(p.get("note_id", "")),
                    query=str(p.get("query", "")),
                    cancel_event=h.cancel_event,
                ),
                source="memory",
            ),
            replace=True,
        )
        self.registry.register(
            CapabilitySpec(
                name="memory.list_notes",
                title_tr="Kayıtlı kalıcı hafıza notlarını listele",
                description_tr="SQLite kalıcı hafıza deposundaki mevcut kullanıcı notlarını kimlikleriyle birlikte salt okunur olarak listeler.",
                category="memory",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {"query": {"type": "string", "maxLength": 120}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._memory_list_notes_tool(query=str(p.get("query", "")), cancel_event=h.cancel_event),
                source="memory",
            ),
            replace=True,
        )

    def _register_jarvis_settings_capabilities(self) -> None:
        from .contracts import CapabilitySpec, RiskLevel
        self.registry.register(
            CapabilitySpec(
                name="yaver.get_settings",
                title_tr="Yaver'in hassas olmayan mevcut ayarlarını oku",
                description_tr="Yalnızca mevcut Yaver ayarları veya kullanıcının koyduğu yasaklar (`owner_bans`) sorulduğunda oku; ayar değiştirirken önce çağırmadan doğrudan yaver_update_setting kullan.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._yaver_get_settings_tool(),
                source="jarvis_settings",
            ),
            replace=True,
        )
        _SETTING_ENUM = [
            "theme",
            "spoken_replies",
            "voice_response_length",
            "text_response_length",
            "speech_rate",
            "volume",
            "reduced_motion",
            "desktop_notifications",
            "orb_panel_open",
            "wake_word_enabled",
            "address_name",
            "default_language",
            "auto_fallback_enabled",
            "auto_fallback_priority",
        ]
        self.registry.register(
            CapabilitySpec(
                name="yaver.update_setting",
                title_tr="Yaver ayarlarını güncelle ve doğrula",
                description_tr="Hassas olmayan Yaver ayarlarını tek çağrıda (`setting`+`value` veya toplu `updates`) günceller ve doğrular; değerler açıksa önce get_settings gerekmez.",
                category="system",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "setting": {"type": "string", "enum": _SETTING_ENUM},
                        "value": {"description": "Hedef değer (bool/sayı/metin)."},
                        "provider": {"type": "string", "enum": ["codex", "antigravity_acp", "openai_api"]},
                        "rank": {"type": "integer", "minimum": 1, "maximum": 3},
                        "updates": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 10,
                            "items": {"x_model": {"type": "object", "description": "setting/value/provider/rank"}, 
                                "type": "object",
                                "required": ["setting"],
                                # Same names/values as the top-level fields; the handler validates each item.
                                "properties": {"setting": {"type": "string"}, "value": {},
                                               "provider": {"type": "string"}, "rank": {"type": "integer"}},
                                "additionalProperties": False,
                            },
                        },
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._yaver_update_setting_tool(p),
                source="jarvis_settings",
            ),
            replace=True,
        )

    def _yaver_get_settings_tool(self) -> dict[str, Any]:
        ctrl = self._controller_ref
        if ctrl is None or getattr(ctrl, "preferences", None) is None:
            return {"ok": False, "verified": False, "error": "Yaver ayar deposu şu anda erişilebilir değil."}
        v = dict(ctrl.preferences.values)
        settings = {
            "theme": str(v.get("theme", "obsidian")),
            "spoken_replies": bool(v.get("spokenReplies", True)),
            "voice_response_length": str(v.get("voiceResponseLength", "short")),
            "text_response_length": str(v.get("textResponseLength", "balanced")),
            "speech_rate": round(float(v.get("speechRate", 0.95)), 2),
            "volume": round(float(v.get("volume", 0.8)), 2),
            "reduced_motion": bool(v.get("reducedMotion", False)),
            "desktop_notifications": bool(v.get("desktopNotifications", True)),
            "orb_panel_open": bool(v.get("orbPanelOpen", False)),
            "wake_word_enabled": bool(v.get("wakeWordEnabled", False)),
            "address_name": str(v.get("addressName", "")),
            "default_language": str(v.get("defaultLanguage", "tr")),
            "auto_fallback_enabled": bool(v.get("autoFallbackEnabled", False)),
            "auto_fallback_order": list(ctrl.autoFallbackOrder),
        }
        readonly_sensitive = {
            "mode": str(v.get("selectedMode", "Sadece Öneri")),
            "chat_provider": str(v.get("chatProvider", "")),
            "auto_fallback_allow_paid_api": bool(ctrl.autoFallbackAllowPaidApi),
            "openai_budget_display": str(ctrl.openaiBudgetDisplay),
        }
        try:  # the owner's own words; only the owner takes them back, in the chat ("bluetooth yasağını kaldır")
            readonly_sensitive["owner_bans"] = [{"text": b.text, "everywhere": b.always, "since": time.strftime("%Y-%m-%d", time.localtime(b.said_at))}
                                                for b in self.auth_engine.owner.standing()]
        except Exception:
            readonly_sensitive["owner_bans"] = "okunamadı"
        summary = (
            "Yaver mevcut hassas olmayan ayarları:\n"
            f"• Tema: {settings['theme']} · Hareketi azalt: {settings['reduced_motion']} · Yaver paneli: {settings['orb_panel_open']}\n"
            f"• Sesli yanıt: {settings['spoken_replies']} · Sesli uzunluk: {settings['voice_response_length']} · Yazılı uzunluk: {settings['text_response_length']}\n"
            f"• Konuşma hızı: {settings['speech_rate']} · Ses düzeyi: {settings['volume']} · Uyandırma sözcüğü: {settings['wake_word_enabled']}\n"
            f"• Bildirimler: {settings['desktop_notifications']} · Dil: {settings['default_language']} · Hitap adı: {settings['address_name'] or '(yok)'}\n"
            f"• Otomatik yedek sağlayıcı: {settings['auto_fallback_enabled']} · Öncelik sırası: {' -> '.join(settings['auto_fallback_order'])}\n"
            f"• Yalnız elle değiştirilebilen hassas ayarlar: mod={readonly_sensitive['mode']}, ücretli yedek izni={readonly_sensitive['auto_fallback_allow_paid_api']}, bütçe={readonly_sensitive['openai_budget_display']}"
        )
        return {
            "ok": True,
            "verified": True,
            "settings": settings,
            "sensitive_manual_only": readonly_sensitive,
            "summary": summary,
        }

    def _yaver_update_setting_tool(self, params: dict[str, Any]) -> dict[str, Any]:
        ctrl = self._controller_ref
        if ctrl is None or getattr(ctrl, "preferences", None) is None:
            return {"ok": False, "verified": False, "error": "Yaver ayar deposu şu anda erişilebilir değil."}
        raw_updates = params.get("updates")
        if isinstance(raw_updates, list) and raw_updates:
            results: list[dict[str, Any]] = []
            summaries: list[str] = []
            all_ok = True
            for item in raw_updates[:10]:
                if not isinstance(item, dict):
                    all_ok = False
                    results.append({"ok": False, "verified": False, "error": "Geçersiz ayar güncelleme girdisi."})
                    continue
                res = self._yaver_update_setting_tool(item)
                results.append(res)
                if not res.get("ok"):
                    all_ok = False
                summaries.append(str(res.get("summary") or res.get("error") or ""))
            return {
                "ok": all_ok,
                "verified": all(bool(r.get("verified")) for r in results) and bool(results),
                "results": results,
                "summary": "\n".join(s for s in summaries if s),
            }
        setting = str(params.get("setting") or "").strip()
        if not setting:
            return {"ok": False, "verified": False, "error": "Güncellenecek ayar (`setting` veya `updates`) belirtilmelidir."}
        raw_val = params.get("value")

        def _parse_bool(val) -> bool | None:
            if isinstance(val, bool):
                return val
            if isinstance(val, str):
                low = val.strip().casefold()
                if low in ("true", "1", "evet", "acik", "açık", "on", "aktif"):
                    return True
                if low in ("false", "0", "hayir", "hayır", "kapali", "kapalı", "off", "pasif"):
                    return False
            return None

        before_vals = dict(ctrl.preferences.values)

        if setting == "theme":
            val = str(raw_val or "").strip().casefold()
            aliases = {"obsidian": "obsidian", "siyah": "obsidian", "koyu": "obsidian", "dark": "obsidian",
                       "classic_blue": "classic_blue", "klasik mavi": "classic_blue", "mavi": "classic_blue", "blue": "classic_blue",
                       "sandstone": "sandstone", "kumtaşı": "sandstone", "kumtasi": "sandstone", "açık": "sandstone",
                       "acik": "sandstone", "light": "sandstone", "aydınlık": "sandstone"}
            target = aliases.get(val, "")
            if target not in ("obsidian", "classic_blue", "sandstone"):
                return {"ok": False, "verified": False, "error": "Geçersiz tema. Seçenekler: 'obsidian' (Obsidian Siyah), 'classic_blue' (Klasik Mavi) veya 'sandstone' (Kumtaşı, açık)."}
            self._invoke_on_gui(lambda: ctrl.setThemeName(target))
            actual = str(ctrl.preferences.values.get("theme", ""))
            ok = (actual == target)
            return {"ok": ok, "verified": ok, "setting": setting, "previous": before_vals.get("theme"), "value": actual,
                    "summary": f"Yaver teması '{actual}' olarak güncellendi ve doğrulandı."}

        if setting == "spoken_replies":
            b = _parse_bool(raw_val)
            if b is None:
                return {"ok": False, "verified": False, "error": "spoken_replies için açık (true) veya kapalı (false) belirtilmelidir."}
            self._invoke_on_gui(lambda: (ctrl.preferences.set(spokenReplies=b), ctrl.preferencesChanged.emit(), ctrl.stateChanged.emit()))
            actual = bool(ctrl.preferences.values.get("spokenReplies"))
            return {"ok": actual == b, "verified": actual == b, "setting": setting, "previous": bool(before_vals.get("spokenReplies")), "value": actual,
                    "summary": f"Sesli yanıtlar {'açıldı' if actual else 'kapatıldı'} ve doğrulandı."}

        if setting in ("voice_response_length", "text_response_length"):
            val = str(raw_val or "").strip().casefold()
            aliases = {"short": "short", "kisa": "short", "kısa": "short",
                       "balanced": "balanced", "dengeli": "balanced", "orta": "balanced",
                       "detailed": "detailed", "detayli": "detailed", "detaylı": "detailed", "uzun": "detailed"}
            target = aliases.get(val, "")
            if target not in ("short", "balanced", "detailed"):
                return {"ok": False, "verified": False, "error": "Yanıt uzunluğu 'short' (kısa), 'balanced' (dengeli) veya 'detailed' (detaylı) olmalıdır."}
            pref_key = "voiceResponseLength" if setting == "voice_response_length" else "textResponseLength"
            self._invoke_on_gui(lambda: (ctrl.preferences.set(**{pref_key: target}), ctrl.preferencesChanged.emit(), ctrl.stateChanged.emit()))
            actual = str(ctrl.preferences.values.get(pref_key, ""))
            return {"ok": actual == target, "verified": actual == target, "setting": setting, "previous": before_vals.get(pref_key), "value": actual,
                    "summary": f"{'Sesli' if setting == 'voice_response_length' else 'Yazılı'} yanıt uzunluğu '{actual}' olarak güncellendi ve doğrulandı."}

        if setting == "speech_rate":
            try:
                num = round(float(raw_val), 2)
            except (TypeError, ValueError):
                return {"ok": False, "verified": False, "error": "speech_rate 0.75 ile 1.35 arasında bir sayı olmalıdır."}
            if not (0.75 <= num <= 1.35):
                return {"ok": False, "verified": False, "error": "speech_rate 0.75 ile 1.35 aralığında olmalıdır."}
            self._invoke_on_gui(lambda: (ctrl.preferences.set(speechRate=num), ctrl.preferencesChanged.emit()))
            actual = round(float(ctrl.preferences.values.get("speechRate", 0.95)), 2)
            return {"ok": abs(actual - num) <= 0.01, "verified": abs(actual - num) <= 0.01, "setting": setting, "previous": before_vals.get("speechRate"), "value": actual,
                    "summary": f"Konuşma hızı {actual} olarak güncellendi ve doğrulandı."}

        if setting == "volume":
            try:
                num = float(raw_val)
            except (TypeError, ValueError):
                return {"ok": False, "verified": False, "error": "volume 0.10 ile 1.00 arasında (veya yüzde 10-100) olmalıdır."}
            if 1.0 < num <= 100.0:
                num = round(num / 100.0, 2)
            num = round(num, 2)
            if not (0.1 <= num <= 1.0):
                return {"ok": False, "verified": False, "error": "volume 0.10 ile 1.00 aralığında olmalıdır."}
            self._invoke_on_gui(lambda: (ctrl.preferences.set(volume=num), ctrl.preferencesChanged.emit()))
            actual = round(float(ctrl.preferences.values.get("volume", 0.8)), 2)
            return {"ok": abs(actual - num) <= 0.02, "verified": abs(actual - num) <= 0.02, "setting": setting, "previous": before_vals.get("volume"), "value": actual,
                    "summary": f"Ses düzeyi %{int(round(actual * 100))} ({actual}) olarak güncellendi ve doğrulandı."}

        if setting in ("reduced_motion", "desktop_notifications", "orb_panel_open", "wake_word_enabled", "auto_fallback_enabled"):
            b = _parse_bool(raw_val)
            if b is None:
                return {"ok": False, "verified": False, "error": f"{setting} için açık (true) veya kapalı (false) belirtilmelidir."}
            key_map = {
                "reduced_motion": ("reducedMotion", "Hareketi azalt"),
                "desktop_notifications": ("desktopNotifications", "Masaüstü bildirimleri"),
                "orb_panel_open": ("orbPanelOpen", "Yaver paneli"),
                "wake_word_enabled": ("wakeWordEnabled", "'Yaver uyan' uyandırma sözcüğü"),
                "auto_fallback_enabled": ("autoFallbackEnabled", "Otomatik yedek sağlayıcı"),
            }
            pref_key, label_tr = key_map[setting]
            if setting == "auto_fallback_enabled":
                self._invoke_on_gui(lambda: ctrl.setAutoFallbackEnabled(b))
            else:
                self._invoke_on_gui(lambda: (ctrl.preferences.set(**{pref_key: b}), ctrl.preferencesChanged.emit(), ctrl.stateChanged.emit()))
            actual = bool(ctrl.preferences.values.get(pref_key))
            return {"ok": actual == b, "verified": actual == b, "setting": setting, "previous": bool(before_vals.get(pref_key)), "value": actual,
                    "summary": f"{label_tr} {'açıldı' if actual else 'kapatıldı'} ve doğrulandı."}

        if setting == "default_language":
            val = str(raw_val or "").strip().casefold()
            target = "tr" if val in ("tr", "turkce", "türkçe", "turkish") else ("en" if val in ("en", "ingilizce", "english") else "")
            if target not in ("tr", "en"):
                return {"ok": False, "verified": False, "error": "Varsayılan dil 'tr' (Türkçe) veya 'en' (İngilizce) olmalıdır."}
            self._invoke_on_gui(lambda: (ctrl.preferences.set(defaultLanguage=target), ctrl.preferencesChanged.emit()))
            actual = str(ctrl.preferences.values.get("defaultLanguage", ""))
            return {"ok": actual == target, "verified": actual == target, "setting": setting, "previous": before_vals.get("defaultLanguage"), "value": actual,
                    "summary": f"Varsayılan yanıt dili '{actual}' olarak güncellendi ve doğrulandı."}

        if setting == "address_name":
            name = " ".join(str(raw_val or "").strip().split())[:40]
            from ..actions.catalog import credential as _is_cred
            if name and _is_cred(name):
                return {"ok": False, "verified": False, "error": "Hitap adı hassas kimlik bilgisi içeremez."}
            self._invoke_on_gui(lambda: (ctrl.preferences.set(addressName=name), ctrl.preferencesChanged.emit()))
            actual = str(ctrl.preferences.values.get("addressName", ""))
            return {"ok": actual == name, "verified": actual == name, "setting": setting, "previous": before_vals.get("addressName", ""), "value": actual,
                    "summary": f"Hitap adı '{actual or '(temizlendi)'}' olarak güncellendi ve doğrulandı."}

        if setting == "auto_fallback_priority":
            prov = str(params.get("provider") or "").strip()
            rank = params.get("rank")
            if prov not in ("codex", "antigravity_acp", "openai_api") or not isinstance(rank, int) or not (1 <= rank <= 3):
                return {"ok": False, "verified": False, "error": "Öncelik sırası için geçerli sağlayıcı ('codex', 'antigravity_acp', 'openai_api') ve 1–3 arası sıra (rank) gerekir."}
            before_ord = list(ctrl.autoFallbackOrder)
            self._invoke_on_gui(lambda: ctrl.setAutoFallbackProviderPriority(prov, rank))
            after_ord = list(ctrl.autoFallbackOrder)
            ok = (after_ord[rank - 1] == prov)
            return {"ok": ok, "verified": ok, "setting": setting, "previous": before_ord, "value": after_ord,
                    "summary": f"Yedek sağlayıcı önceliği güncellendi ve doğrulandı: {' → '.join(after_ord)}"}

        return {"ok": False, "verified": False, "error": f"'{setting}' ayarı desteklenmiyor veya hassas olduğu için yalnızca Ayarlar ekranından elle değiştirilebilir."}

    def _weather_forecast_tool(self, *, location: str = "", days: int = 1, calendar_week: bool = False, question: str = "") -> dict[str, Any]:
        from ..network.research_cache import ResearchCache, cached_forecast, store_weather_forecast
        from ..network.services import _asked_day_parts, forecast, locate

        prefs = self._preferences_getter() if callable(self._preferences_getter) else {}
        saved_place = prefs.get("weatherPlace") if isinstance(prefs, dict) else None
        place = None
        q = str(location or "").strip()
        if q:
            matches = locate(q)
            if not matches:
                return {"ok": False, "verified": True, "error": f"'{q}' için konum bulunamadı."}
            place = matches[0]
        elif isinstance(saved_place, dict) and saved_place.get("latitude") is not None and saved_place.get("longitude") is not None:
            place = saved_place
        elif isinstance(prefs, dict) and str(prefs.get("savedLocation") or "").strip() and prefs.get("locationUseAllowed", True):
            # Settings → "Kayıtlı konum" stores the name first and geocodes in the background; until that
            # finishes `weatherPlace` is empty. Resolve the saved name here instead of asking the user
            # for a location they already saved (2026-12-12 live: "Hangi şehir?" right after saving).
            saved_name = str(prefs.get("savedLocation")).strip()
            matches = locate(saved_name)
            if not matches:
                return {"ok": False, "verified": True,
                        "error": f"Kayıtlı konum '{saved_name}' haritada bulunamadı; Ayarlar'dan konumu düzeltebilirsin."}
            place = matches[0]
        else:
            return {"ok": False, "verified": True, "error": "Kayıtlı hava durumu konumu bulunmuyor; lütfen şehir veya ilçe adı belirt."}

        cache_path = self.runtime_dir.parent / "research-cache.sqlite3"
        cache = ResearchCache(cache_path) if cache_path.parent.exists() else None
        req_days = max(1, min(16, int(days or 1)))
        res = cached_forecast(cache, place, req_days, calendar_week=calendar_week, question=question)
        if res and _asked_day_parts(question) and not any(
                isinstance(c, dict) and c.get("dayParts") for c in (res.get("all_weather") or res.get("weather") or [])):
            res = None  # cached before hourly day parts existed; a part-of-day question needs fresh hourly data
        if res and _asked_day_parts(question) and re.search(r"(?i)r[üu]zg[âa]r|f[ıi]rt[ıi]na|esinti", question or "") and not any(
                "rüzgâr" in " ".join(map(str, (c.get("dayParts") or {}).values()))
                for c in (res.get("all_weather") or res.get("weather") or []) if isinstance(c, dict)):
            res = None  # cached day parts predate per-part wind (2026-12-13); a wind question needs it
        if not res:
            res = forecast(place, req_days, calendar_week=calendar_week, question=question, cache=cache)
            if cache and cache.usable:
                store_weather_forecast(cache, place, res)
        return {
            "ok": True,
            "verified": True,
            "provider": res.get("provider", "Open-Meteo"),
            "cached": bool(res.get("cache_hit")),
            "days": res.get("days", req_days),
            "place": res.get("place", place),
            "current": res.get("current", {}),
            "weather": res.get("weather", []),
            "card": res.get("card", {}),
            "summary": res.get("text", ""),
        }

    def _register_weather_capability(self) -> None:
        from .contracts import CapabilitySpec
        self.registry.register(
            CapabilitySpec(
                name="weather.forecast",
                title_tr="Doğrudan hava durumu tahmini al (tarayıcı açmaz)",
                description_tr="Kayıtlı konumu veya verilen şehri kullanarak Open-Meteo / MET Norway üzerinden anlık ve 1–16 günlük hava durumu, yağış olasılığı ve kar bilgisi alır; tarayıcı otomasyonu açmaz.",
                category="weather",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "location": {"type": "string", "maxLength": 120},
                        "days": {"type": "integer", "minimum": 1, "maximum": 16},
                        "calendar_week": {"type": "boolean"},
                        "question": {"type": "string", "maxLength": 200},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._weather_forecast_tool(
                    location=str(p.get("location", "")),
                    days=int(p.get("days", 1)),
                    calendar_week=bool(p.get("calendar_week", False)),
                    question=str(p.get("question", "")),
                ),
                source="weather",
            ),
            replace=True,
        )
        self.registry.register(
            CapabilitySpec(
                name="learning.search_lessons",
                title_tr="Öğrenilmiş derslerde ara",
                description_tr="Yaver'in ortak öğrenme hafızasında doğrulanmış dersleri ve alternatif stratejileri arar (salt okunur).",
                category="learning",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "minLength": 1, "maxLength": 200},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 10},
                    },
                    "required": ["query"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.learning_bridge.read_only_tool_dispatch("learning.search_lessons", p),
                source="learning",
            ),
            replace=True,
        )
        self.registry.register(
            CapabilitySpec(
                name="learning.list_skills",
                title_tr="Hazır ve öğrenilmiş becerileri listele",
                description_tr="Yaver'in hazır Linux becerilerini ve sonradan öğrenilmiş becerilerini listeler veya arar (salt okunur).",
                category="learning",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "source": {"type": "string", "enum": ["all", "bundled", "learned"]},
                        "category": {"type": "string", "maxLength": 48},
                        "query": {"type": "string", "maxLength": 200},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 80},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.learning_bridge.read_only_tool_dispatch("learning.list_skills", p),
                source="learning",
            ),
            replace=True,
        )
        self.registry.register(
            CapabilitySpec(
                name="learning.get_skill",
                title_tr="Beceri yönergesini oku",
                description_tr="Bütünlüğü SHA-256 ve HMAC ile doğrulanan etkin bir becerinin adımlarını okur (salt okunur).",
                category="learning",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {"slug": {"type": "string", "minLength": 2, "maxLength": 48}},
                    "required": ["slug"],
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.learning_bridge.read_only_tool_dispatch("learning.get_skill", p),
                source="learning",
            ),
            replace=True,
        )
        self.registry.register(
            CapabilitySpec(
                name="task.update_plan",
                title_tr="Çalışma planını ve hipotezleri güncelle",
                description_tr="Çok adımlı veya sorun giderme görevinde adım durumlarını ve hipotezleri kaydeder; sistemi değiştirmez.",
                category="tasks",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "steps": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "step": {"type": "string", "maxLength": 400},
                                    "verify_with": {"type": "string", "maxLength": 96,
                                                    "description": "Sonucu doğrulayan Yaver yetenek adı. Bu alan araç çalıştırmaz."},
                                    "status": {"type": "string", "enum": ["pending", "in_progress", "completed", "blocked", "skipped"]},
                                },
                                "required": ["step", "status"],
                            },
                            "maxItems": 12,
                        },
                        "hypotheses": {
                            "type": "array",
                            "items": {
                                "type": "object",
                                "properties": {
                                    "hypothesis": {"type": "string", "maxLength": 400},
                                    "status": {"type": "string", "enum": ["testing", "confirmed", "ruled_out"]},
                                    "evidence": {"type": "string", "maxLength": 400},
                                },
                                "required": ["hypothesis", "status"],
                            },
                            "maxItems": 8,
                        },
                        "note": {"type": "string", "maxLength": 600},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: {
                    "ok": True,
                    "verified": True,
                    "steps": list(p.get("steps") or []),
                    "hypotheses": list(p.get("hypotheses") or []),
                    "note": str(p.get("note") or "")[:240],
                    "summary": (
                        f"Plan güncellendi ({len(p.get('steps') or [])} adım, "
                        f"{len(p.get('hypotheses') or [])} hipotez)."
                    ),
                },
                source="tasks",
            ),
            replace=True,
        )

    def _invoke_on_gui(self, fn):
        app = QCoreApplication.instance()
        if app is None or QThread.currentThread() == app.thread():
            return fn()
        box = {"done": threading.Event(), "val": None, "err": None, "fn": fn}
        self._guiCallRequested.emit(box)
        if not box["done"].wait(timeout=3.0):
            raise TimeoutError("Arayüz köprüsü yanıt vermedi.")
        if box["err"] is not None:
            raise box["err"]
        return box["val"]

    def _run_gui_call(self, box) -> None:
        try:
            box["val"] = box["fn"]()
        except Exception as exc:
            box["err"] = exc
        finally:
            box["done"].set()

    # ---- Configuration / Lifecycle ----

    def set_task_store(self, store) -> None:
        self._task_store = store

    def bind_controller(self, controller) -> None:
        """Bind parent Controller reference for non-destructive unified Yaver Doctor checks."""
        self._controller_ref = controller

    def bind_runtime(self, runtime) -> None:
        """Attach the canonical AgentRuntime (CodexAppServerRuntime) for native tool approvals."""
        self._runtime = runtime

    def present_runtime_approval(self, approval) -> None:
        """Surface an immutable digest-bound native tool approval on the standard QML approval card."""
        if approval is None or getattr(approval, "plan", None) is None:
            return
        self.control_presence.end()
        plan = approval.plan
        self._plan = plan
        self._runtime_approval_id = str(approval.approval_id)
        self._runtime_approval_call_id = approval.call_id
        self._runtime_approval_persist = approval.persist_details
        self._awaiting_approval = True
        self._state = ExecutionState.AWAITING_APPROVAL
        self._step_rows = [
            {
                "stepId": s.step_id,
                "index": idx,
                "title": s.title_tr,
                "capability": s.capability,
                "state": StepState.PENDING.value,
                "displayState": "Onay bekliyor",
                "summary": approval.summary_tr,
                "verified": False,
                "durationMs": 0,
            }
            for idx, s in enumerate(plan.steps, start=1)
        ]
        detail = str(approval.summary_tr or "").removeprefix(f"{approval.title_tr} — ").strip()
        self._status = (
            f"{approval.title_tr} onay bekliyor ({approval.risk.label_tr}). "
            f"{detail}"
        ).strip()
        if self._runtime_approval_persist and self._task_store is not None:
            try:
                self._task_store.save(plan, "Onay bekliyor", self._status)
            except Exception:
                pass
        self.changed.emit()

    def resolve_runtime_approval(self, approval_id: str, approved: bool, summary: str) -> None:
        """Clear or update the QML approval card once a native tool approval is resolved."""
        if not self._runtime_approval_id or self._runtime_approval_id != approval_id:
            return
        plan = self._plan
        self._runtime_approval_id = ""
        call_id, self._runtime_approval_call_id = self._runtime_approval_call_id, ""
        persist, self._runtime_approval_persist = self._runtime_approval_persist, True
        self._awaiting_approval = False
        if approved:
            self.control_presence.end()
            self._state = ExecutionState.RUNNING
            self._status = summary or "Onaylanan araç çalıştırılıyor…"
        else:
            self._state = ExecutionState.DENIED
            self._status = summary or "İşlem reddedildi."
            self._plan = None
        if persist and plan is not None and self._task_store is not None:
            if approved:
                self._approved_tool_plans[call_id] = plan
            try:
                self._task_store.save(plan, "Çalışıyor" if approved else "Reddedildi", self._status)
            except Exception:
                pass
        self.changed.emit()

    def register_direct_root_plan(self, call_id: str, plan: ExecutionPlan, *, persist: bool = True) -> None:
        """Register a direct Root-mode operation for İşlem Geçmişi recording on the GUI thread.

        Note: May be called from the MCP HTTP worker thread, so never touch SQLite directly here;
        `record_runtime_tool` persists to `TaskStore` safely on the Qt main thread once the tool finishes.
        """
        if not persist or not call_id or plan is None or self._task_store is None:
            return
        self._approved_tool_plans[call_id] = plan

    def record_runtime_tool(self, record) -> bool:
        plan = self._approved_tool_plans.pop(record.call_id, None)
        if plan is None or self._task_store is None:
            return False
        state = "Tamamlandı" if record.ok else "Başarısız"
        detail = str(getattr(record, "summary_tr", "") or "").strip()
        summary = detail[:400] if detail else ("Onaylanan araç tamamlandı." if record.ok else "Onaylanan araç tamamlanamadı.")
        try:
            self._task_store.save(plan, state, summary, duration_ms=record.elapsed_ms)
            return True
        except Exception:
            return False

    def finish_runtime_tools(self) -> None:
        if self._awaiting_approval and self._runtime_approval_id:
            self.resolve_runtime_approval(
                self._runtime_approval_id,
                False,
                "Sohbet turu sonlandığı için bekleyen onay kapatıldı.",
            )
        plans = self._approved_tool_plans
        self._approved_tool_plans = {}
        if self._task_store is None:
            return
        for plan in plans.values():
            try:
                self._task_store.save(plan, "İptal edildi", "Tur sonlandı; araç sonucu doğrulanamadı.")
            except (OSError, ValueError, RuntimeError):
                pass

    def set_workspace_root(self, workspace: Path | None) -> None:
        self.files.set_workspace_root(workspace)
        self._workspace_root = str(workspace.resolve()) if workspace else ""

    @property
    def workspace_root(self) -> str:
        return self._workspace_root

    @property
    def effective_workspace(self) -> Path:
        """Where files really go: the owner's chosen folder, else Yaver's own workspace."""
        return Path(self._workspace_root) if self._workspace_root else self.runtime_dir.parent / "workspace"

    @workspace_root.setter
    def workspace_root(self, value: str | Path | None) -> None:
        if value:
            p = Path(str(value)).resolve()
            self.files.set_workspace_root(p)
            self._workspace_root = str(p)
            if hasattr(self, "browser") and self.browser is not None:
                self.browser.workspace_root = p
        else:
            self.files.set_workspace_root(None)
            self._workspace_root = ""
            if hasattr(self, "browser") and self.browser is not None:
                self.browser.workspace_root = None

    def _on_portal_control_changed(self, active: bool, session_handle: str, devices: int, bus) -> None:
        """Bind or detach WaylandPortalInputController when a unified ScreenCast+RemoteDesktop session changes."""
        if active and self._mode is Mode.ROOT and session_handle and (int(devices) & 3):
            try:
                session = self.desktop_backend.portal_session
                streams = getattr(session, "streams", ())
                node, props = streams[0] if streams else (None, {})
                props = props if isinstance(props, dict) else {}
                def pair(value):
                    return tuple(int(n) for n in value) if isinstance(value, (tuple, list)) and len(value) == 2 and all(type(n) is int for n in value) else None

                stream_size = pair(props.get("logical_size") or props.get("size"))
                source_type = props.get("source_type")
                # On KDE Plasma Wayland single-monitor sessions, RemoteDesktop.Start may omit
                # source_type or position; default monitor origin to (0, 0) and size from Qt/KScreen.
                if stream_size is None:
                    try:
                        from ..actions.screen_share import detect_connected_monitors
                        mons = detect_connected_monitors()
                        prim = next((m for m in mons if m.get("primary")), mons[0] if mons else None)
                        if prim and int(prim.get("width") or 0) > 0 and int(prim.get("height") or 0) > 0:
                            stream_size = (int(prim["width"]), int(prim["height"]))
                    except Exception:
                        stream_size = None
                if source_type in (1, None):
                    stream_position = pair(props.get("position")) or (0, 0)
                else:
                    stream_position = pair(props.get("position"))

                self.portal_input.attach_shared_session(
                    bus, session_handle, int(devices), stream_node=node,
                    stream_size=stream_size,
                    stream_position=stream_position,
                )
            except Exception:
                self.portal_input.detach_shared_session("Birleşik fiziksel kontrol oturumu bağlanamadı.")
        else:
            if getattr(self.portal_input, "_shared_session", False):
                self.portal_input.detach_shared_session("Fiziksel masaüstü kontrol izni kapatıldı.")
            elif self.portal_input.active and self._mode is Mode.ADVICE:
                self.portal_input.stop()
        self.changed.emit()

    def set_active_conversation(self, conversation_id: str) -> None:
        """Bind AgentService to a specific conversation, strictly isolating checkpoints & pending approvals."""
        cid = str(conversation_id or "").strip()
        if cid != self._active_conversation_id:
            self._active_conversation_id = cid
            self._session_context.clear()
            self.gate.clear()
            self.unified_observer.invalidate("conversation_changed")
            self.executor.verification_engine.set_active_conversation(cid)
            if self._plan is not None and self._awaiting_approval:
                self._plan = None
                self._awaiting_approval = False
                self._state = ExecutionState.CANCELLED
                self._status = "Yeni konuşmaya geçildiği için önceki onay bekleyen plan temizlendi."
                self._step_rows = []
            if self._runtime is not None:
                self._runtime.on_conversation_changed(cid)
            self.changed.emit()

    def clear_session_context(self) -> None:
        self._session_context.clear()
        self.gate.clear()

    def interrupted_tasks(self, *, conversation_id: str = "") -> list[dict[str, Any]]:
        """Return safely preserved interrupted tasks (never auto-replayed)."""
        return self.task_context.list_interrupted(conversation_id=conversation_id)

    def read_click_target(self, capability: str, params: dict) -> dict:
        """The control a click would press, read from the page or the screen; {} when there is nothing to read."""
        try:
            if capability in ("interaction.click_control", "interaction.click_ref"):
                name, app = self.interaction.control_behind(capability, params)
                backend = getattr(self.desktop, "desktop_backend", None) or getattr(self, "desktop_backend", None)
                return backend.read_click_target("desktop.perform_action", {"app_id": app, "name": name}) if backend is not None else {}
            if capability == "browser.click_element":
                return self.browser.describe_element(str(params.get("selector") or ""))
            backend = getattr(self.desktop, "desktop_backend", None) or getattr(self, "desktop_backend", None)
            return backend.read_click_target(capability, params) if backend is not None else {}
        except Exception:
            # Not read is not the same as nothing there: on a page that publishes, the owner is asked.
            return {} if capability == "browser.click_element" else {"label": "", "editor": True, "unreadable": True}

    def begin_task_scope(
        self,
        *,
        conversation_id: str,
        user_query: str,
        mode: Mode | None = None,
        origin: TrustBoundary = TrustBoundary.USER,
        provider: str = "",
        answered: str = "",
        is_followup: bool = True,
    ):
        """Merkezi Tam Yetki V3 görev kapsamı başlatır veya devam turunda korur."""
        eff_mode = mode if mode is not None else self._mode
        return self.auth_engine.begin_task_scope(
            conversation_id=conversation_id,
            user_query=user_query,
            mode=eff_mode,
            origin=origin,
            provider=provider,
            answered=answered,
            is_followup=is_followup,
        )

    def mark_injection_tainted(self, conversation_id: str, reason: str, *, provider: str = "") -> None:
        """Dış içerikte prompt-injection saptandığında merkezi yetki kapsamını lekeler."""
        self.auth_engine.mark_tainted(conversation_id, reason, provider=provider)

    def set_mode(self, mode: Mode) -> None:
        if self._mode != mode:
            self.gate.clear()
            if mode is Mode.ADVICE:
                self.auth_engine.revoke_elevated_grants("mode_downgrade")
            # Switching to Advice IMMEDIATELY terminates physical desktop control authorization.
            # Switching back to Root NEVER silently re-enables an observation-only session.
            if mode is Mode.ADVICE and (self.portal_input.active or self.portal_input.pending):
                if getattr(self.portal_input, "_shared_session", False):
                    self.portal_input.detach_shared_session("Sadece Öneri moduna geçildi; fiziksel kontrol kapatıldı.")
                else:
                    self.portal_input.stop()
            if self._busy:
                self.cancel()
            elif self._plan is not None and self._awaiting_approval:
                self._plan = None
                self._awaiting_approval = False
                self._state = ExecutionState.CANCELLED
                self._status = "Çalışma modu değiştiği için bekleyen ajan planı geçersiz kılındı."
                self._step_rows = []
            self._mode = mode
            if self._runtime is not None:
                self._runtime.on_mode_changed(mode)
            self.unified_observer.invalidate("mode_changed")
            self.changed.emit()

    # ---- Qt Properties for QML ----

    @Property(bool, notify=changed)
    def active(self) -> bool:
        return self._busy or (self._plan is not None and self._awaiting_approval)

    @Property(bool, notify=changed)
    def busy(self) -> bool:
        return self._busy

    @Property(str, notify=changed)
    def state(self) -> str:
        return self._state.value

    @Property(str, notify=changed)
    def displayState(self) -> str:
        return self._state.display_tr

    @Property(str, notify=changed)
    def status(self) -> str:
        return self._status

    @Property("QVariantMap", notify=changed)
    def plan(self) -> dict[str, Any]:
        if self._plan is None:
            return {}
        data = self._plan.public()
        data["awaitingApproval"] = self._awaiting_approval
        data["displayState"] = self._state.display_tr
        return data

    @Property("QVariantList", notify=changed)
    def steps(self) -> list[dict[str, Any]]:
        return list(self._step_rows)

    @Property(float, notify=changed)
    def progress(self) -> float:
        if not self._step_rows:
            return 0.0
        done = sum(1 for r in self._step_rows if r.get("state") in ("completed", "failed", "skipped", "cancelled", "timed_out"))
        return done / len(self._step_rows)

    @Property(bool, notify=changed)
    def canApprove(self) -> bool:
        return bool(
            self._plan is not None
            and self._awaiting_approval
            and not self._busy
            and self._mode is Mode.ROOT
            and not self._plan.is_expired()
        )

    @Property(bool, notify=changed)
    def canCancel(self) -> bool:
        return self._busy or self._awaiting_approval

    @Property(int, notify=changed)
    def capabilityCount(self) -> int:
        return len(self.registry)

    @Property(int, notify=changed)
    def operationalMemoryCount(self) -> int:
        return len(self.operational_memory.list_lessons(limit=120))

    @Property("QVariantList", notify=changed)
    def operationalMemoryLessons(self) -> list[dict[str, Any]]:
        return self.operational_memory.list_lessons(limit=40)

    @Slot()
    def clearOperationalMemory(self) -> None:
        self.operational_memory.clear()
        self.changed.emit()

    @Property("QVariantList", notify=changed)
    def mcpServers(self) -> list[dict[str, Any]]:
        return self.mcp.list_servers()

    @Property(str, notify=changed)
    def mcpStatus(self) -> str:
        return self._mcp_status

    @Slot(str)
    def connectMcpServer(self, server_name: str) -> None:
        if self._busy:
            self._mcp_status = "Aktif bir ajan görevi sürerken MCP bağlantısı değiştirilemez."
            self.changed.emit()
            return
        try:
            specs = self.mcp.connect_and_discover(server_name)
            self._mcp_status = f"MCP '{server_name}' bağlandı ({len(specs)} araç keşfedildi)."
        except Exception as exc:
            self._mcp_status = str(exc)[:240]
        self.changed.emit()

    @Slot(str)
    def disconnectMcpServer(self, server_name: str) -> None:
        self.mcp.disconnect_server(server_name)
        self._mcp_status = f"MCP '{server_name}' bağlantısı kesildi."
        self.changed.emit()

    @Property("QVariantMap", notify=changed)
    def browserBackends(self) -> dict[str, Any]:
        return evaluate_browser_backends()

    @Property("QVariantMap", notify=changed)
    def lastOutcome(self) -> dict[str, Any]:
        return self._last_outcome.to_public_dict() if self._last_outcome else {}

    @Property("QVariantMap", notify=changed)
    def lastLoopTrace(self) -> dict[str, Any]:
        return dict(self._last_loop_trace)

    @Property("QVariantMap", notify=changed)
    def desktopBackendStatus(self) -> dict[str, Any]:
        return self.desktop_backend.backend_status()

    @Property(bool, notify=changed)
    def portalInputActive(self) -> bool:
        return bool(self.portal_input.active)

    @Property(bool, notify=changed)
    def portalInputPending(self) -> bool:
        return bool(self.portal_input.pending)

    @Property(str, notify=changed)
    def portalInputStatus(self) -> str:
        return str(self.portal_input.status)

    @Slot(result=str)
    def requestPortalInput(self) -> str:
        """Open the official KDE XDG RemoteDesktop Portal permission dialog (Root mode + explicit gesture only)."""
        try:
            if not self.portal_input.active and not self.portal_input.pending:
                self.portal_input.request_session(self._mode, explicit_gesture=True)
            self.changed.emit()
            return self.portal_input.status
        except PolicyError as exc:
            self.changed.emit()
            return str(exc)

    @Slot()
    def stopPortalInput(self) -> None:
        session = self.desktop_backend.portal_session
        if getattr(self.portal_input, '_shared_session', False) and hasattr(session, 'disable_control'):
            session.disable_control('Kullanıcı kontrolü durdurdu')
        self.portal_input.stop()
        self.changed.emit()

    # ---- Desktop completion notifications ----

    _NOTIFY_LOCK = threading.Lock()
    _NOTIFY_RECENT: dict[tuple[str, str], float] = {}
    _LAST_NOTIFICATION_ID: int = 0

    @classmethod
    def maybe_notify_completion(
        cls,
        state_val: str,
        *,
        enabled: bool = True,
        window_active: bool = False,
        duration_ms: int = 0,
        iterations: int = 0,
        dedup_key: str = "",
        cooldown_s: float = 15.0,
        wait_for_id: bool = False,
        route_page: str = "overview",
    ) -> bool:
        """Send a privacy-safe local desktop notification when Yaver is not focused (never exposes task secrets)."""
        if (not enabled) or window_active:
            return False
        # Notify only for meaningful tasks (>= 2.5s or >= 2 steps) or authorization pauses
        if state_val != "awaiting_approval" and duration_ms < 2500 and iterations < 2:
            return False
        notify_bin = Path("/usr/bin/notify-send")
        if not notify_bin.is_file():
            return False
        title_body = {
            "completed": ("Görev tamamlandı", "Sonuç sohbet ekranında hazır."),
            "partial": ("Görev kısmen tamamlandı", "Özet ve kalan adımlar sohbet ekranında."),
            "awaiting_approval": ("Onay gerekiyor", "Devam etmek için açık onayınız gerekiyor."),
            "failed": ("Görev tamamlanamadı", "Ayrıntılar sohbet ve İşlem Kayıtlarında."),
            "cancelled": ("Görev iptal edildi", "İşlem kullanıcı isteğiyle durduruldu."),
        }.get(state_val)
        if not title_body:
            return False
        now = time.monotonic()
        dkey = (str(state_val), str(dedup_key or "default")[:80])
        with cls._NOTIFY_LOCK:
            expired = [k for k, ts in cls._NOTIFY_RECENT.items() if (now - ts) > max(60.0, cooldown_s * 4)]
            for k in expired:
                cls._NOTIFY_RECENT.pop(k, None)
            prev_ts = cls._NOTIFY_RECENT.get(dkey)
            if prev_ts is not None and (now - prev_ts) < max(0.0, float(cooldown_s)):
                return False
            cls._NOTIFY_RECENT[dkey] = now
        if not wait_for_id:
            # Clickable path: the GUI router adds 'Ayrıntıları aç' and opens the page where the result is.
            from .. import desktop_notifications as _dn
            with _dn._ROUTER_LOCK:
                router = _dn._ACTIVE_ROUTER
            if router is not None:
                try:
                    if router.send(title_body[0], title_body[1], urgency="normal", app_name="Yaver Linux",
                                   category="yaver.automation",
                                   route={"page": route_page or "overview", "detail_id": ""}):
                        return True
                except Exception:
                    pass
        return cls._plain_notify(notify_bin, title_body, wait_for_id)

    @classmethod
    def _plain_notify(cls, notify_bin: Path, title_body: tuple[str, str], wait_for_id: bool) -> bool:
        from ..desktop_notifications import jarvis_icon_path
        import subprocess as _sp
        cmd = [str(notify_bin), "-a", "Yaver Linux", "-i", jarvis_icon_path(), "-n", jarvis_icon_path(), "-h", "string:desktop-entry:yaver-linux", "-t", "4000"]
        if wait_for_id:
            cmd.append("-p")
        cmd.extend([title_body[0], title_body[1]])
        try:
            if wait_for_id:
                cp = _sp.run(cmd, capture_output=True, text=True, timeout=3.0, shell=False, check=False)
                raw_id = (cp.stdout or "").strip()
                cls._LAST_NOTIFICATION_ID = int(raw_id) if raw_id.isdigit() else 0
                return cp.returncode == 0
            _sp.Popen(
                cmd,
                stdout=_sp.DEVNULL,
                stderr=_sp.DEVNULL,
                stdin=_sp.DEVNULL,
                shell=False,
            )
            return True
        except (OSError, _sp.SubprocessError):
            return False

    def submit_plan(self, plan: ExecutionPlan) -> tuple[str, str]:
        """Submit a validated ExecutionPlan.

        Returns (status_kind, immediate_message):
        - ('started', '') if execution began asynchronously (caller waits for `finished` signal)
        - ('awaiting_approval', message) if Root approval card is shown
        - ('blocked', message) if Suggestion mode or policy denied
        """
        if self._busy:
            return "blocked", "Başka bir ajan görevi şu anda çalışıyor; önce durdurabilirsin."

        self.gate.clear()
        self._plan = plan
        self._step_rows = [
            {
                "stepId": s.step_id,
                "index": idx,
                "title": s.title_tr,
                "capability": s.capability,
                "state": StepState.PENDING.value,
                "displayState": StepState.PENDING.display_tr,
                "summary": "",
                "verified": False,
                "durationMs": 0,
            }
            for idx, s in enumerate(plan.steps, start=1)
        ]

        decision = self.gate.evaluate(plan, self._mode)
        if not decision.allowed:
            self._awaiting_approval = False
            self._state = ExecutionState.DENIED
            self._status = decision.suggestion_preview_tr or decision.reason_tr
            if self._task_store is not None:
                try:
                    self._task_store.save(plan, "Planlandı", self._status)
                except Exception:
                    pass
            self.changed.emit()
            return "blocked", self._status

        if decision.requires_approval:
            self._awaiting_approval = True
            self._state = ExecutionState.AWAITING_APPROVAL
            self._status = (
                f"{plan.title_tr} hazır ({len(plan.steps)} adım · {plan.max_risk.label_tr}). "
                f"{decision.reason_tr}"
            )
            if self._task_store is not None:
                try:
                    self._task_store.save(plan, "Onay bekliyor", self._status)
                except Exception:
                    pass
            self.changed.emit()
            return "awaiting_approval", self._status

        # Auto-authorized (R0 in any mode, or low-risk reversible R1 in Root mode)
        self._start_execution(plan, approval_token="")
        return "started", ""

    def local_read_plan(self, capability: str, params: dict, plan_id: str) -> ExecutionPlan:
        """Resolve an explicit local command against the same registry and policy as model tools."""
        from .codex_runtime import SCREEN_TOOL_CAPABILITIES
        from .runtime import is_network_tool

        spec = self.registry.get(capability)
        if (spec is None or spec.source.startswith('mcp:') or not spec.read_only
                or spec.risk is not RiskLevel.READ_ONLY or not spec.idempotent
                or is_network_tool(capability)
                or capability in SCREEN_TOOL_CAPABILITIES
                or capability.startswith(('clipboard.', 'attachments.'))):
            raise PolicyError('Bu yetenek doğrudan yerel ve salt okunur olarak kullanılamıyor.')
        validated = self.registry.validate_params(capability, params)
        return ExecutionPlan(
            plan_id, spec.title_tr, spec.title_tr, self._mode.value,
            (ActionPlanStep('read', capability, spec.title_tr, validated),),
            spec.risk, time.monotonic(), workspace_root=self.workspace_root,
        )

    def local_quick_plan(self, text: str, plan_id: str, *, input_control: bool) -> ExecutionPlan | None:
        """Plan for a short desktop request with one meaning; no model is asked. See `quick_tasks`."""
        from .quick_tasks import needs_input_control, parse_quick_task
        task = parse_quick_task(text)
        if task is None or (needs_input_control(task) and not input_control):
            return None
        spec = self.registry.get("desktop.quick_task")
        validated = self.registry.validate_params("desktop.quick_task", {**task, "instruction": text.strip()[:460]})
        return ExecutionPlan(
            plan_id, spec.title_tr, spec.title_tr, self._mode.value,
            (ActionPlanStep("quick", "desktop.quick_task", spec.title_tr, validated, timeout_s=20.0, max_retries=0),),
            spec.risk, time.monotonic(), workspace_root=self.workspace_root,
        )

    def authorize_local_call(self, capability: str, params: dict, text: str, conversation_id: str) -> AuthorizationDecision:
        """Modele sorulmadan yapılan masaüstü işlemi için, modelin araçlarıyla aynı merkezi karar."""
        return self.auth_engine.authorize(AuthorizationRequest(
            capability=capability, params=self.registry.validate_params(capability, params), mode=self._mode,
            spec=self.registry.get(capability), source="user" if str(text or "").strip() else "unknown",
            conversation_id=conversation_id, provider="plan",
            workspace_root=str(self.workspace_root or ""), user_query=text, file_service=self.files,
            desktop_service=self.desktop, admin_service=self.system_admin, target_reader=self.read_click_target))

    def local_call_plan(self, capability: str, params: dict, plan_id: str) -> ExecutionPlan:
        """Merkezi karar onay istediğinde kullanıcıya gösterilecek tek adımlık plan."""
        spec = self.registry.get(capability)
        validated = self.registry.validate_params(capability, params)
        return ExecutionPlan(
            plan_id, spec.title_tr, spec.title_tr, self._mode.value,
            (ActionPlanStep("local", capability, spec.title_tr, validated, timeout_s=20.0, max_retries=0),),
            spec.risk, time.monotonic(), workspace_root=self.workspace_root,
        )

    def local_convert_plan(self, text: str, plan_id: str) -> ExecutionPlan | None:
        """Plan for a literal conversion request whose files exist; runs in the background under the normal policy."""
        from .format_convert import CATEGORY, format_of, parse_request
        params = parse_request(text)
        if params is None:
            return None
        boundary = Path(self.workspace_root).resolve() if self.workspace_root else self.files.root.resolve()
        try:
            items = self.converter.expand_sources(params["sources"], params.get("source_format", ""), boundary)
        except PolicyError:
            return None  # the agent can search for the file
        # An impossible route or a missing tool is also answered here: the converter already knows the exact reason.
        video = any(CATEGORY.get(format_of(p.name)) == "video" for p in items)
        if sum(p.stat().st_size for p in items) > (20 if video else 60) * 1024 ** 2:
            return None  # long work belongs to the cancellable agent turn, not to the short local plan
        spec = self.registry.get("convert.files")
        validated = self.registry.validate_params("convert.files", params)
        return ExecutionPlan(
            plan_id, spec.title_tr, spec.title_tr, self._mode.value,
            (ActionPlanStep("convert", "convert.files", spec.title_tr, validated, timeout_s=110.0, max_retries=0),),
            spec.risk, time.monotonic(), workspace_root=self.workspace_root,
        )

    @Slot(str)
    def approvePlan(self, digest: str = "") -> None:
        if not self._plan or not self._awaiting_approval or self._busy:
            return
        if digest and digest != self._plan.digest:
            self._status = "Plan içeriği değişti; eski onay geçersiz. Lütfen güncel planı incele."
            self.changed.emit()
            return
        if self._runtime_approval_id and self._runtime is not None:
            self.control_presence.end()
            aid = self._runtime_approval_id
            self._runtime.approve_pending(aid)
            return
        try:
            record = self.gate.issue_approval(self._plan, self._mode, origin=TrustBoundary.USER)
        except PolicyError as exc:
            self._status = str(exc)
            self._awaiting_approval = False
            self._state = ExecutionState.DENIED
            self.changed.emit()
            self.finished.emit(self._plan.plan_id, self._status)
            return
        self._awaiting_approval = False
        self.started.emit(self._plan.plan_id, self._plan.title_tr)
        self._start_execution(self._plan, approval_token=record.token)

    @Slot()
    def rejectPlan(self) -> None:
        if self._runtime_approval_id and self._runtime is not None:
            aid = self._runtime_approval_id
            self._runtime.reject_pending(aid)
            return
        if self._busy:
            self.cancel()
            return
        if self._plan is None or not self._awaiting_approval:
            return
        plan = self._plan
        for step in plan.steps:
            self.auth_engine.note_refused(self._active_conversation_id, step.capability, step.params)
        self.gate.clear()
        self._awaiting_approval = False
        self._state = ExecutionState.DENIED
        self._status = "Kullanıcı ajan planını reddetti; hiçbir işlem yapılmadı."
        if self._task_store is not None:
            try:
                self._task_store.save(plan, "Reddedildi", self._status)
            except Exception:
                pass
        self._plan = None
        self.changed.emit()
        self.finished.emit(plan.plan_id, self._status)

    @Slot()
    def cancel(self) -> None:
        self.gate.clear()
        if hasattr(self, "multi_agent") and self.multi_agent is not None:
            self.multi_agent.cancel_all("Kullanıcı işlemi durdurdu.")
        if self._runtime is not None and self._runtime.active:
            self._runtime.cancel_turn()
            self.finish_runtime_tools()
            self._runtime_approval_id = ""
            self._awaiting_approval = False
            self._plan = None
            self._state = ExecutionState.CANCELLED
            self._status = "İşlem durduruldu."
            self.changed.emit()
            return
        if self._current_handle is not None:
            self._current_handle.cancel()
        self.executor.cancel_active()
        if self._awaiting_approval and not self._busy and self._plan is not None:
            plan = self._plan
            self._awaiting_approval = False
            self._state = ExecutionState.CANCELLED
            self._status = "Bekleyen ajan planı iptal edildi."
            if self._task_store is not None:
                try:
                    self._task_store.save(plan, "İptal edildi", self._status)
                except Exception:
                    pass
            self._plan = None
            self.changed.emit()
            self.finished.emit(plan.plan_id, self._status)
            return
        if self._busy:
            self._status = "İşlem durduruluyor…"
            self.changed.emit()

    def _start_execution(self, plan: ExecutionPlan, *, approval_token: str) -> None:
        self._busy = True
        self._state = ExecutionState.RUNNING
        self._status = f"Çalıştırılıyor: {plan.steps[0].title_tr}"
        handle = ExecutionHandle(plan)
        self._current_handle = handle
        self.changed.emit()

        mode_snapshot = self._mode

        def _worker():
            import time as _t
            trace = LoopTrace()
            t_obs1 = _t.monotonic()
            before_obs = self.observer.capture()
            trace.record_phase("observe", int(round((_t.monotonic() - t_obs1) * 1000)), f"apps={len(before_obs.user_app_pids)}")

            t_exec = _t.monotonic()
            outcome = self.executor.execute_plan(
                plan,
                mode_snapshot,
                approval_token=approval_token,
                on_step_update=lambda sr, h: self._stepUpdated.emit(sr, h),
                handle=handle,
            )
            trace.record_phase("execute", int(round((_t.monotonic() - t_exec) * 1000)), f"state={outcome.state.value}")

            t_obs2 = _t.monotonic()
            after_obs = self.observer.capture()
            diff = after_obs.diff_from(before_obs)
            trace.observation_diff = diff
            trace.record_phase("observe_again", int(round((_t.monotonic() - t_obs2) * 1000)), f"started={diff['started_apps']} stopped={diff['stopped_apps']}")

            t_ver = _t.monotonic()
            indep_ok, checks = self.verifier.verify_outcome(outcome)
            trace.independent_verified = indep_ok
            trace.independent_checks = [
                {"capability": c.capability, "passed": c.passed, "evidence": c.evidence, "mismatch": c.mismatch_reason}
                for c in checks
            ]
            trace.record_phase("independent_verify", int(round((_t.monotonic() - t_ver) * 1000)), f"checks={len(checks)} ok={indep_ok}")

            # Anti-false-success invariant: if execution claimed COMPLETED but independent verification failed, override!
            if outcome.state == ExecutionState.COMPLETED and not indep_ok:
                mismatches = "; ".join(c.mismatch_reason for c in checks if not c.passed and c.mismatch_reason)
                outcome = ExecutionOutcome(
                    plan_id=outcome.plan_id,
                    digest=outcome.digest,
                    title_tr=outcome.title_tr,
                    state=ExecutionState.FAILED,
                    summary_tr=f"Bağımsız sonuç doğrulaması başarısız oldu; işlem tamamlandı olarak bildirilmedi: {mismatches}",
                    step_results=outcome.step_results,
                    completed_steps=outcome.completed_steps,
                    failed_steps=outcome.failed_steps or [s.step_id for s in plan.steps],
                    duration_ms=outcome.duration_ms,
                    error=mismatches or "Bağımsız doğrulama uyuşmazlığı.",
                    artifacts=outcome.artifacts,
                )

            self._last_loop_trace = {
                "plan_id": plan.plan_id,
                "phases": trace.phases,
                "observation_diff": trace.observation_diff,
                "independent_verified": trace.independent_verified,
                "independent_checks": trace.independent_checks,
                "recovery_attempts": trace.recovery_attempts,
            }
            self._executionDone.emit(plan, outcome)

        t = threading.Thread(target=_worker, name="jarvis-agent-run", daemon=True)
        self._worker_thread = t
        t.start()

    def _on_step_updated(self, step_result: StepResult | None, handle: ExecutionHandle) -> None:
        if handle is not self._current_handle:
            return
        for row in self._step_rows:
            sid = row["stepId"]
            st = handle.step_states.get(sid)
            if st is not None:
                row["state"] = st.value
                row["displayState"] = st.display_tr
            if step_result is not None and sid == step_result.step_id:
                row["summary"] = step_result.summary_tr or step_result.error
                row["verified"] = step_result.verified
                row["durationMs"] = step_result.duration_ms
        active_row = next((r for r in self._step_rows if r["stepId"] == handle.current_step_id), None)
        if active_row:
            self._status = f"Adım {active_row['index']}/{len(self._step_rows)}: {active_row['title']}"
        self.changed.emit()

    def _on_execution_done(self, plan: ExecutionPlan, outcome: ExecutionOutcome) -> None:
        self._busy = False
        self._awaiting_approval = False
        self._current_handle = None
        self._last_outcome = outcome
        self._last_completed_plan_digest = getattr(plan, "digest", "") or ""
        self._state = outcome.state
        self._status = outcome.summary_tr

        # Sync final step rows from outcome
        by_id = {r.step_id: r for r in outcome.step_results}
        for row in self._step_rows:
            sr = by_id.get(row["stepId"])
            if sr is not None:
                row["state"] = sr.state.value
                row["displayState"] = sr.state.display_tr
                row["summary"] = sr.summary_tr or sr.error
                row["verified"] = sr.verified
                row["durationMs"] = sr.duration_ms

        # Update session artifacts for natural contextual follow-ups ("oluşturduğun klasörü aç", "içine not.txt oluştur", "açtığın uygulamayı kapat")
        if outcome.artifacts:
            for k in ("last_file", "last_dir", "created_path", "target_path", "absolute_path", "app_id", "last_app"):
                if outcome.artifacts.get(k):
                    self._session_context[k] = outcome.artifacts[k]
            for path_key in ("absolute_path", "created_path", "target_path"):
                val = outcome.artifacts.get(path_key)
                if val:
                    p = Path(str(val))
                    if p.is_file():
                        self._session_context["last_file"] = str(p)
                    elif p.is_dir():
                        self._session_context["last_dir"] = str(p)
            if outcome.artifacts.get("app_id") and not self._session_context.get("last_app"):
                self._session_context["last_app"] = str(outcome.artifacts["app_id"])
        for sr in outcome.step_results:
            if sr.state == StepState.COMPLETED and isinstance(sr.data, dict):
                self.last_plan_step = (plan.plan_id, sr.capability, sr.data)
                app_name = sr.data.get("app_id") or sr.data.get("app_name") or sr.data.get("desktop_id")
                if sr.capability in ("desktop.launch_app", "desktop.focus_app") and app_name:
                    self._session_context["last_app"] = str(app_name)
                if sr.capability == "files.rename" and sr.data.get("new_path"):
                    np = Path(str(sr.data["new_path"]))
                    if np.is_file():
                        self._session_context["last_file"] = str(np)
                    elif np.is_dir():
                        self._session_context["last_dir"] = str(np)
                if sr.capability in ("files.mkdir", "files.create_file", "files.write_file", "files.copy", "files.move"):
                    p_str = sr.data.get("absolute_path") or sr.data.get("path") or sr.data.get("destination")
                    if p_str:
                        p = Path(str(p_str))
                        if p.is_file():
                            self._session_context["last_file"] = str(p)
                        elif p.is_dir():
                            self._session_context["last_dir"] = str(p)

        self._session_context["last_request"] = getattr(plan, "request_text", "") or getattr(plan, "title_tr", "")
        self._session_context["last_outcome_summary"] = outcome.summary_tr[:600]
        self._session_context["last_outcome_state"] = outcome.state.value
        self._session_context["last_outcome_error"] = outcome.error[:300]

        if outcome.state.is_terminal:
            self._plan = None

        if self._task_store is not None:
            try:
                self._task_store.save(
                    plan,
                    outcome.state.display_tr,
                    outcome.summary_tr,
                    duration_ms=outcome.duration_ms,
                    error=outcome.error,
                )
            except Exception:
                pass

        self.changed.emit()
        self.finished.emit(plan.plan_id, outcome.summary_tr)

    def close(self) -> None:
        self.cancel()
        if self._worker_thread is not None and self._worker_thread.is_alive():
            self._worker_thread.join(timeout=2.0)
        self.control_presence.close()
        self.desktop_backend.close()
        self.generated_apps.close()
        self.portal_input.close()
        self.interaction.atspi.close_thread_connection()
        self.mcp.close()
        if hasattr(self, "learning_store") and self.learning_store is not None:
            self.learning_store.close()
        self.step_journal.release()
        self.browser.close()
        try:
            from .ocr import close_ocr_worker
            close_ocr_worker()
        except Exception:
            pass
        self.executor.close()
