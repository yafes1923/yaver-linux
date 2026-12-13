"""Yaver Linux Phase 6 — Autonomous Learning & Controlled Self-Improvement Package."""
from __future__ import annotations

from .bundled_skills import BundledSkillLibrary, CATEGORY_ORDER
from .desktop_profiler import DesktopMethodProfiler, METHOD_LABELS_TR, METHOD_TIER_PRIORITY
from .distiller import EpisodeInput, LearningDistiller
from .env_adapter import EnvironmentProfile, adapt_text_to_environment, detect_environment_profile
from .guard import IMMUTABLE_SECURITY_FILES, GuardVerdict, LearningSecurityGuard
from .guardian_profiler import (
    ALLOWED_WORKLOADS,
    IMMUTABLE_CRITICAL_CEILINGS,
    GuardianBehaviorProfiler,
    detect_active_workload,
)
from .proposals import ControlledProposalManager
from .researcher import RESEARCH_TOPICS, AutonomousResearchService, run_due_research_headless
from .shared_runtime import SharedLearningRuntimeBridge
from .skills import SkillCompiler
from .store import DEFAULT_SETTINGS, LearningStore, current_os_fingerprint, fademem_confidence
from .turkish_nlp import (
    build_fts_search_text,
    expand_turkish_query_synonyms,
    normalize_turkish_text,
    tokenize_turkish,
    turkish_light_stem,
)

__all__ = [
    "ALLOWED_WORKLOADS",
    "AutonomousResearchService",
    "ControlledProposalManager",
    "DEFAULT_SETTINGS",
    "DesktopMethodProfiler",
    "EpisodeInput",
    "GuardVerdict",
    "GuardianBehaviorProfiler",
    "IMMUTABLE_CRITICAL_CEILINGS",
    "IMMUTABLE_SECURITY_FILES",
    "LearningDistiller",
    "LearningSecurityGuard",
    "LearningStore",
    "METHOD_LABELS_TR",
    "METHOD_TIER_PRIORITY",
    "RESEARCH_TOPICS",
    "SharedLearningRuntimeBridge",
    "SkillCompiler",
    "build_fts_search_text",
    "current_os_fingerprint",
    "detect_active_workload",
    "expand_turkish_query_synonyms",
    "fademem_confidence",
    "normalize_turkish_text",
    "run_due_research_headless",
    "tokenize_turkish",
    "turkish_light_stem",
]
