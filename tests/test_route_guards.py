"""Structural guard: no API route can be added without the right authorization dependency.

Any route whose path contains {client_id} must depend on get_client_context;
any route containing {firm_id} must depend on get_firm_context; every other /api
route must require a logged-in user unless explicitly listed as public.
"""

from fastapi.routing import APIRoute

from app.authz import get_client_context, get_current_user, get_firm_context
from app.main import app

PUBLIC_ROUTES = {
    ("GET", "/api/health"),
    ("GET", "/api/health/deep"),
    ("POST", "/api/auth/signup"),
    ("POST", "/api/auth/login"),
}


def _api_routes():
    """Flatten routes, including FastAPI's lazily included routers."""
    stack, out = list(app.routes), []
    while stack:
        r = stack.pop()
        if isinstance(r, APIRoute):
            out.append(r)
        elif hasattr(r, "original_router"):
            stack.extend(r.original_router.routes)
    return [r for r in out if r.path.startswith("/api/")]


def _dependency_calls(dependant):
    calls = set()
    for d in dependant.dependencies:
        calls.add(d.call)
        calls |= _dependency_calls(d)
    return calls


def test_route_inventory_is_discovered():
    assert len(_api_routes()) >= 14


def test_every_api_route_has_the_required_authorization_dependency():
    problems = []
    for route in _api_routes():
        calls = _dependency_calls(route.dependant)
        for method in route.methods:
            key = (method, route.path)
            if "{client_id}" in route.path and get_client_context not in calls:
                problems.append(f"{key}: missing get_client_context")
            elif "{firm_id}" in route.path and get_firm_context not in calls:
                problems.append(f"{key}: missing get_firm_context")
            elif key not in PUBLIC_ROUTES and get_current_user not in calls:
                problems.append(f"{key}: not authenticated and not listed as public")
    assert problems == []
