"""Asks the one rule set whether a call would run without a card; saves each test from wiring an engine."""
from yaver_linux.agent.authorization import AuthorizationEngine, AuthorizationRequest


def runs_without_card(capability, params, *, mode, verdict, spec, file_service=None, desktop_service=None, admin_service=None,
                      conversation_id="", workspace_root="", user_query="", tainted_by_injection=False, auth_engine=None):
    return (auth_engine or AuthorizationEngine()).authorize(AuthorizationRequest(
        capability=capability, params=params, mode=mode, spec=spec, verdict=verdict, file_service=file_service,
        desktop_service=desktop_service, admin_service=admin_service, conversation_id=conversation_id,
        workspace_root=workspace_root, user_query=user_query, tainted_by_injection=tainted_by_injection,
        # Test helper simulates an authorized user turn unless tainted_by_injection is explicitly True.
        source="tainted" if tainted_by_injection else "user",
    )).outcome in ("allow", "allow_direct_root")


def no_boundary(capability, params, *, admin_service=None, instruction=""):
    """The boundary rules alone, for tests about one action rather than about a task."""
    from types import SimpleNamespace
    from yaver_linux.agent.boundaries import find_boundary
    from yaver_linux.agent.contracts import RiskLevel

    return find_boundary(capability, params, spec=SimpleNamespace(risk=RiskLevel.MEDIUM, reversible=True, title_tr=capability),
                         verdict=None, instruction=instruction, admin_service=admin_service) is None
