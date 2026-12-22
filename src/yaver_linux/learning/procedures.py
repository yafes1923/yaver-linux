"""Find working paths that were repeated across verified turns (pure functions, no model call).

The idea of mining recurring tool sequences comes from OpenUltron's skill discovery (Apache-2.0); no code was
copied. Counting every sequence turned ordinary screen work ("click, capture, click") into skills when replayed
on real history, so only task-specific steps count here.
"""
from __future__ import annotations

import json
import re
from typing import Any, Iterable

MIN_SUPPORT = 3  # separate turns before a repeated path becomes a new skill
EVOLVE_SUPPORT = 2  # turns proving the same extra step of a ready skill that was really used
MAX_STEPS = 5

# Looking, pointing, searching and bookkeeping occur in every kind of task and describe none of them.
_GENERIC_PREFIXES = ("desktop.", "interaction.", "browser.", "web.", "learning.", "memory.", "task.", "tasks.",
                     "agent.", "yaver.")
_GENERIC_STEPS = frozenset({
    "files.read_text", "files.list", "files.stat", "files.find", "files.search_text", "files.user_folders",
    "files.size", "files.mkdir", "workspace.inspect",
})


def is_generic(capability: str) -> bool:
    return capability.startswith(_GENERIC_PREFIXES) or capability in _GENERIC_STEPS


# Advice the base instructions already give for every task; alone it is no lesson.
_ALWAYS_TOLD = ("birbirini beklemeyen okumaları", "planı yalnız başta ve bitişte")
_USER_STEPPED_IN_RE = re.compile(
    r"(?i)kullanıcı onaylamadan önce yeni bir şey yazdı|kullanıcı (?:devraldı|araya girdi|işlemi iptal etti)|farenin denetimi sende")


def user_stepped_in(reason: str) -> bool:
    """The owner took over or changed the request: nothing was wrong with the step itself."""
    return bool(_USER_STEPPED_IN_RE.search(str(reason or "")))


def teaches_nothing(lesson: dict[str, Any]) -> bool:
    """True for a stored method that could not make the next task shorter: it only lists ordinary screen steps, repeats a
    general rule, offers a tool as the alternative to itself, or mistakes the owner stepping in for a failure."""
    if str(lesson.get("kind") or "") not in ("working_method", "alternative_strategy") or lesson.get("pinned") or lesson.get("protected"):
        return False
    scope, body = str(lesson.get("scope_key") or ""), str(lesson.get("lesson_tr") or "")
    if user_stepped_in(body):
        return True
    if lesson.get("kind") == "alternative_strategy":
        failed, _, other = scope.partition("->")
        return bool(other) and failed == other and "aynı aracı bir kez daha kullan" not in body
    if body.startswith("Daha kısa yol:"):
        tips = [t.strip(" .") for t in body.removeprefix("Daha kısa yol:").split(";")]
        return all(not t or t.startswith(_ALWAYS_TOLD) for t in tips)
    if "görevinde doğrulanan adım sırası:" in body:
        steps = [c for c in (scope.partition(":")[2], str(lesson.get("alternative_tr") or "")) if "." in c]
        return bool(steps) and only_screen_steps(steps)
    return scope.startswith("app:") and "görevinde doğrulanan yol:" in body and "kısayolları sırasıyla" not in body


def only_screen_steps(caps: Iterable[str]) -> bool:
    """Looking, pointing, typing and planning are part of every task."""
    return all(c.startswith(("desktop.", "interaction.", "task.", "tasks.", "agent.", "yaver.", "memory.", "learning.")) for c in caps)


def verified_caps(chain: Iterable[Any]) -> list[str]:
    return [str(t.get("cap") or t.get("capability") or "").strip() for t in chain or []
            if isinstance(t, dict) and t.get("ok", True) and t.get("verified", True)
            and (t.get("cap") or t.get("capability"))]


def specific_steps(chain: Iterable[Any]) -> tuple[str, ...]:
    steps: list[str] = []
    for cap in verified_caps(chain):
        if not is_generic(cap) and (not steps or steps[-1] != cap):
            steps.append(cap)
    return tuple(steps)


def _step_signature(step: dict[str, Any]) -> tuple[str, str]:
    cap = str(step.get("cap") or step.get("capability") or "").strip()
    dig = str(step.get("arguments_digest") or "").strip()
    if not dig:
        targets = step.get("targets") or ()
        if isinstance(targets, (list, tuple)) and targets:
            dig = "|".join(str(t) for t in targets[:3])
    if not dig:
        params = step.get("params")
        if isinstance(params, dict):
            parts = [f"{k}={params[k]}" for k in ("url", "path", "target", "app_name", "directory", "query") if params.get(k)]
            if parts:
                dig = "|".join(parts[:3])[:160]
    return cap, dig


def shorter_way(chain: Iterable[Any]) -> str:
    """What the same verified work could save next time, read from its own steps; "" when there is nothing to save.

    Generalizes beyond a single task type: detects consecutive independent reads, duplicate identical read calls,
    multiple sequential web.read_page calls (suggesting batch web.read_pages), redundant plan updates, and
    unnecessary full-screen capture right after an accessibility tree read with no UI change in between."""
    steps = [t for t in chain or [] if isinstance(t, dict) and t.get("ok", True)]
    caps = [str(t.get("cap") or t.get("capability") or "") for t in steps]
    looks = [bool(t.get("read_only")) and not cap.startswith("task.") for t, cap in zip(steps, caps)]
    advice: list[str] = []

    if any(a and b for a, b in zip(looks, looks[1:])):
        advice.append("birbirini beklemeyen okumaları ve son denetimleri aynı anda iste")
    if caps.count("web.read_page") >= 2:
        advice.append("birden çok sayfayı tek tek değil web.read_pages ile birlikte oku")
    if caps.count("task.update_plan") > 2:
        advice.append("planı yalnız başta ve bitişte güncelle")

    # Aynı dosyaya art arda 3+ küçük files.patch_text yaması yerine tek toplu güncelleme öner
    consec_patches = 0
    max_consec_patches = 0
    last_patch_target = ""
    for st, cap in zip(steps, caps):
        if cap == "files.patch_text":
            _, target_sig = _step_signature(st)
            if consec_patches == 0 or not target_sig or not last_patch_target or target_sig == last_patch_target:
                consec_patches += 1
            else:
                consec_patches = 1
            last_patch_target = target_sig or last_patch_target
            if consec_patches > max_consec_patches:
                max_consec_patches = consec_patches
        else:
            consec_patches = 0
            last_patch_target = ""
    if max_consec_patches >= 3 or caps.count("files.patch_text") >= 4:
        advice.append("aynı dosyaya art arda küçük yama yerine tek toplu güncelleme yap")

    if caps.count("browser.open_local_preview") >= 2:
        advice.append("yerel önizlemeyi tüm düzenlemeleri bitirdikten sonra tek seferde aç")

    # Aynı hedefe tekrarlı özdeş okuma tespiti (ör. aynı dosyayı veya sayfayı iki kez okumak)
    seen_reads: set[tuple[str, str]] = set()
    dup_read = False
    for t, cap, is_look in zip(steps, caps, looks):
        if not is_look:
            seen_reads.clear()  # Değişiklik sonrası yeniden okuma meşru doğrulamadır!
            continue
        sig = _step_signature(t)
        if sig[1] and sig in seen_reads:
            dup_read = True
            break
        if sig[1]:
            seen_reads.add(sig)
    if dup_read:
        advice.append("değişiklik olmadan aynı hedefi tekrar okuma")

    # Arayüz değişikliği yokken erişilebilirlik okumasının hemen ardından tam ekran görüntüsü alma
    for prev_cap, cur_cap in zip(caps, caps[1:]):
        if prev_cap in ("desktop.get_app_state", "desktop.get_tree_page") and cur_cap == "desktop.capture_screen":
            advice.append("erişilebilirlik ağacı yeterliyse ek tam ekran görüntüsü alma")
            break

    return f" Daha kısa yol: {'; '.join(advice[:4])}." if advice else ""


def build_safe_procedure_template(
    chain: Iterable[Any],
    *,
    goal_signature: str = "",
    had_untrusted_input: bool = False,
) -> dict[str, Any] | None:
    """Freefall tarzı kayıt/yeniden yürütme fikrini güvenli beceri şablonuna dönüştürür.

    Önemli güvenlik ilkeleri:
    - Asla ham piksel koordinatı, ham pano/kullanıcı içeriği veya dış sayfa metni saklamaz.
    - Yalnızca doğrulanmış görev-özgü yetenek sırasını (capability template) ve zorunlu
      çalışma zamanı ön-denetim koşullarını (`recheck_screen`, `recheck_files`, `recheck_permissions`)
      çıkarır; koşul değişmişse şablon otomatik tekrarlanmaz.
    """
    if had_untrusted_input:
        return None
    raw_steps = [t for t in chain or [] if isinstance(t, dict) and t.get("ok", True) and t.get("verified", True)]
    if len(raw_steps) < 2:
        return None
    # Gereksiz ardışık özdeş salt-okunur adımları ayıkla (değişiklik sonrası doğrulama korunur!)
    pruned: list[str] = []
    last_ro_sig: tuple[str, str] | None = None
    for st in raw_steps:
        cap = str(st.get("cap") or st.get("capability") or "").strip()
        if not cap or cap == "task.update_plan":
            continue
        is_ro = bool(st.get("read_only"))
        sig = _step_signature(st)
        if is_ro and sig[1] and sig == last_ro_sig:
            continue
        pruned.append(cap)
        last_ro_sig = sig if is_ro else None
    if len(pruned) < 2:
        return None
    has_ui = any(c.startswith(("desktop.", "browser.", "interaction.")) for c in pruned)
    has_files = any(c.startswith(("files.", "office.", "documents.", "archive.")) for c in pruned)
    return {
        "goal_signature": str(goal_signature or "")[:120],
        "steps": pruned[:10],
        "shorter_way_tr": shorter_way(raw_steps).strip(),
        "preconditions": {
            "recheck_screen": has_ui,
            "recheck_files": has_files,
            "recheck_permissions": True,
            "require_post_verification": True,
            "allow_blind_coordinate_replay": False,
        },
    }


def _contains(steps: tuple[str, ...], part: tuple[str, ...]) -> bool:
    return any(steps[i:i + len(part)] == part for i in range(len(steps) - len(part) + 1))


def repeated_path(current: tuple[str, ...], history: list[tuple[str, ...]]) -> tuple[tuple[str, ...], int]:
    """Longest run of different steps in `current` seen in at least MIN_SUPPORT turns of `history`."""
    for length in range(min(MAX_STEPS, len(current)), 1, -1):
        best: tuple[tuple[str, ...], int] = ((), 0)
        for i in range(len(current) - length + 1):
            part = current[i:i + length]
            if len(set(part)) < 2:
                continue
            support = sum(_contains(steps, part) for steps in history)
            if support >= MIN_SUPPORT and support > best[1]:
                best = (part, support)
        if best[0]:
            return best
    return (), 0


def trusted_episodes(store: Any, *, limit: int = 120) -> list[dict[str, Any]]:
    """Recent verified turns that saw no untrusted content and were not corrected, newest first."""
    with store._lock:
        rows = store._conn.execute(
            """
            SELECT goal_signature, tool_chain_json, applied_skill_slugs_json FROM learning_episodes
            WHERE verified = 1 AND had_untrusted_input = 0 AND user_corrected = 0
              AND outcome_class IN ('first_attempt_success', 'recovered_success')
            ORDER BY created_at DESC LIMIT ?
            """, (int(limit),)).fetchall()
    return [{"goal": str(r["goal_signature"] or ""), "chain": json.loads(r["tool_chain_json"] or "[]"),
             "skills": json.loads(r["applied_skill_slugs_json"] or "[]")} for r in rows]
