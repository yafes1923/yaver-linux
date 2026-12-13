"""Development-only unseen holdout evaluator and pass^k consistency runner for Yaver Linux.

Evaluates the real Yaver Controller + AgentRuntime (Codex or Antigravity ACP) in a temporary
isolated profile without touching personal memory, settings, or paid APIs.
Reports only directly observable metrics (never conflates model turns with provider requests/tokens).
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from PySide6.QtCore import QEventLoop, QTimer, QUrl
from PySide6.QtWidgets import QApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete

from yaver_linux.controller import Controller


def run_pass_k(
    holdout_path: Path,
    *,
    provider: str = "codex",
    model: str = "",
    k: int = 3,
    task_ids: list[str] | None = None,
    output_path: Path | None = None,
) -> dict:
    spec = json.loads(holdout_path.read_text(encoding="utf-8"))
    tasks = spec.get("tasks") or []
    if task_ids:
        selected = [t for t in tasks if t["id"] in set(task_ids)]
    else:
        selected = [t for t in tasks if t.get("pass3_eligible")]

    with tempfile.TemporaryDirectory(prefix="jarvis-eval-holdout-") as td:
        td_path = Path(td)
        ws = td_path / "ws"
        ws.mkdir()
        os.environ["QML_DISK_CACHE_PATH"] = str(td_path / "qml-cache")
        QQuickStyle.setStyle("Basic")
        app = QApplication.instance() or QApplication(["jarvis-eval-holdout"])
        ctrl = Controller(td_path / "runtime", auto_connect=False, memory_directory=td_path / "personal")
        ctrl._agent.workspace_root = str(ws)
        engine = QQmlApplicationEngine()
        engine.addImageProvider("screen-preview", ctrl.visionImages)
        engine.addImageProvider("attachment-preview", ctrl.attachmentImages)
        engine.rootContext().setContextProperty("backend", ctrl)
        results = []
        try:
            engine.load(QUrl.fromLocalFile(str(Path(__file__).resolve().parents[1] / "src/yaver_linux/ui/Main.qml")))
            assert engine.rootObjects(), "Main.qml yüklenemedi"

            c_loop = QEventLoop()
            if provider == "antigravity_acp":
                ctrl.setChatProvider("antigravity_acp")
                ctrl.acp_provider.modelsChanged.connect(lambda _: c_loop.quit())
                ctrl.acp_provider.error.connect(lambda _: c_loop.quit())
                ctrl.connectAntigravityAcp()
            else:
                ctrl.codex_provider.modelsChanged.connect(lambda _: c_loop.quit())
                ctrl.codex_provider.error.connect(lambda _: c_loop.quit())
                ctrl.session.connect_service(remember=True)
            QTimer.singleShot(20000, c_loop.quit)
            c_loop.exec()

            if not ctrl.provider.authenticated:
                return {"error": f"Provider {provider} not authenticated", "status": ctrl._status}
            if model:
                ctrl.selectModel(model)

            for task in selected:
                trials = []
                for trial_idx in range(1, k + 1):
                    ctrl.clearConversation()
                    ctrl.setMode(task.get("mode", "Sadece Öneri"))
                    t0 = time.monotonic()
                    r_loop = QEventLoop()
                    done = {"status": "timeout"}
                    conn = ctrl.provider.completed.connect(lambda s: (done.__setitem__("status", s), r_loop.quit()))
                    ctrl.sendMessage(task["prompt"])
                    QTimer.singleShot(45000, r_loop.quit)
                    r_loop.exec()
                    try:
                        ctrl.provider.completed.disconnect(conn)
                    except Exception:
                        pass
                    elapsed_ms = round((time.monotonic() - t0) * 1000, 1)
                    reply = ctrl._messages[-1].get("text", "") if ctrl._messages else ""
                    tool_recs = [
                        {"cap": r.capability, "ok": r.ok, "ms": r.elapsed_ms}
                        for r in (ctrl._runtime.turn_records if ctrl._runtime else [])
                    ]
                    passed = (done["status"] == "completed") and bool(reply.strip())
                    trials.append({
                        "trial": trial_idx,
                        "status": done["status"],
                        "passed": passed,
                        "elapsed_ms": elapsed_ms,
                        "tool_calls": tool_recs,
                        "reply": reply[:400],
                    })
                pass_count = sum(1 for tr in trials if tr["passed"])
                results.append({
                    "id": task["id"],
                    "category": task["category"],
                    "prompt": task["prompt"],
                    "trials": trials,
                    "pass_rate": f"{pass_count}/{k}",
                    "pass_all_k": (pass_count == k),
                })
            report = {
                "suite": spec.get("suite"),
                "tier": "real_wayland" if os.environ.get("WAYLAND_DISPLAY") else "offscreen",
                "wayland_display": os.environ.get("WAYLAND_DISPLAY", ""),
                "provider": ctrl.chatProvider,
                "model": ctrl.selectedModel,
                "k": k,
                "quota_after": ctrl._quota,
                "pass_k_tasks_passed": sum(1 for r in results if r["pass_all_k"]),
                "pass_k_tasks_total": len(results),
                "results": results,
            }
        finally:
            delete(engine)
            ctrl.close()
            app.processEvents()

    if output_path is not None:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8")
    return report


def main() -> int:
    ap = argparse.ArgumentParser(description="Yaver Linux Phase 4.4 Holdout & pass^k Evaluator")
    ap.add_argument("--holdout", type=Path, default=Path("tests/advanced_eval/phase44_unseen_holdout.json"))
    ap.add_argument("--provider", choices=("codex", "antigravity_acp"), default="codex")
    ap.add_argument("--model", default="")
    ap.add_argument("--k", type=int, default=3)
    ap.add_argument("--tasks", default="")
    ap.add_argument("--out", type=Path, default=Path(".dev/phase4-hardening/holdout_pass3_results.json"))
    args = ap.parse_args()
    tids = [x.strip() for x in args.tasks.split(",") if x.strip()] if args.tasks else None
    rep = run_pass_k(args.holdout, provider=args.provider, model=args.model, k=args.k, task_ids=tids, output_path=args.out)
    print(json.dumps(rep, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
