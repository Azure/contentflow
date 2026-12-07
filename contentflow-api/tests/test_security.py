"""Authentication, authorization and host-hardening tests (report F-02, F-04, F-14)."""

import re

import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.routing import APIRoute

from app.core.auth import Role
from app.settings import AppSettings
from tests.fakes import ALLOWED_ORIGIN, API_CLIENT_ID, SPA_CLIENT_ID, WORKLOAD_CLIENT_ID

SAMPLE_PIPELINE = """
pipeline:
  name: sample
  executors:
    - id: pass
      type: pass_through
      settings: {}
  execution_sequence: [pass]
"""


def _api_routes(app):
    """Every (method, path) registered under /api, with path parameters filled in."""
    routes = []

    def _walk(items, prefix=""):
        for route in items:
            if isinstance(route, APIRoute):
                full = prefix + route.path
                if full.startswith("/api"):
                    path = re.sub(r"\{[^}]+\}", "x", full)
                    for method in route.methods - {"HEAD", "OPTIONS"}:
                        routes.append((method, path))
            elif hasattr(route, "original_router"):
                _walk(route.original_router.routes, prefix + route.include_context.prefix)
            elif hasattr(route, "routes"):
                _walk(route.routes, prefix)

    _walk(app.router.routes)
    return sorted(set(routes))


def test_every_api_route_rejects_anonymous_callers(client, app):
    routes = _api_routes(app)
    assert len(routes) >= 20, routes
    for method, path in routes:
        response = client.request(method, path, json={})
        assert response.status_code == 401, (method, path, response.status_code)
        assert response.headers["www-authenticate"].startswith("Bearer")


def test_probes_are_anonymous_and_minimal(client):
    assert client.get("/healthz").json() == {"status": "ok"}
    assert client.get("/").json() == {"service": "ContentFlow API"}
    assert client.get("/readyz").status_code in (200, 503)


def test_interactive_docs_disabled_outside_development():
    attrs = AppSettings(load_external=False, ENVIRONMENT="production").get_fastapi_attributes()
    assert attrs["docs_url"] is None and attrs["openapi_url"] is None and attrs["redoc_url"] is None
    assert AppSettings(load_external=False, ENVIRONMENT="production").DEBUG is False


def test_docs_not_served(client):
    assert client.get("/docs").status_code == 404
    assert client.get("/openapi.json").status_code == 404


def test_auth_cannot_be_disabled_outside_development():
    errors = AppSettings(load_external=False, ENVIRONMENT="production", AUTH_ENABLED=False).validate_security()
    assert errors and "AUTH_ENABLED=false" in errors[0]
    missing = AppSettings(load_external=False, ENVIRONMENT="production", AUTH_TENANT_ID="").validate_security()
    assert any("AUTH_TENANT_ID" in e for e in missing)


@pytest.mark.parametrize("case", [
    "missing", "not_bearer", "garbage", "wrong_audience", "wrong_tenant", "wrong_issuer",
    "expired", "bad_signature", "unknown_kid", "hs256",
])
def test_invalid_tokens_are_rejected(client, issuer, case):
    if case == "missing":
        headers = {}
    elif case == "not_bearer":
        headers = {"Authorization": "Basic dXNlcjpwYXNz"}
    elif case == "garbage":
        headers = {"Authorization": "Bearer not-a-jwt"}
    else:
        kwargs = {"roles": ["ContentFlow.Admin"]}
        if case == "wrong_audience":
            kwargs["aud"] = "api://someone-else"
        elif case == "wrong_tenant":
            kwargs["tid"] = "99999999-9999-9999-9999-999999999999"
        elif case == "wrong_issuer":
            kwargs["iss"] = "https://evil.example/v2.0"
        elif case == "expired":
            kwargs["expires_in"] = -3600
        elif case == "bad_signature":
            kwargs["key"] = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        elif case == "unknown_kid":
            kwargs["kid"] = "rotated-away"
        token = issuer.token(**kwargs)
        if case == "hs256":
            import jwt
            token = jwt.encode({"aud": f"api://{API_CLIENT_ID}", "roles": ["ContentFlow.Admin"]}, "secret",
                               algorithm="HS256", headers={"kid": issuer.kid})
        headers = {"Authorization": f"Bearer {token}"}
    response = client.get("/api/pipelines/", headers=headers)
    assert response.status_code == 401, case


def test_unknown_kid_does_not_trigger_repeated_key_fetches(client, issuer, token_validator):
    client.get("/api/pipelines/", headers={"Authorization": f"Bearer {issuer.token(roles=['ContentFlow.Reader'])}"})
    refreshes = token_validator.jwks.refreshes
    for _ in range(5):
        token = issuer.token(roles=["ContentFlow.Reader"], kid="attacker-kid")
        assert client.get("/api/pipelines/", headers={"Authorization": f"Bearer {token}"}).status_code == 401
    assert token_validator.jwks.refreshes == refreshes


def test_client_application_must_be_approved(client, auth):
    response = client.get("/api/pipelines/", headers=auth(Role.READER, azp="55555555-5555-5555-5555-555555555555"))
    assert response.status_code == 403


def test_delegated_token_requires_api_scope(client, auth):
    assert client.get("/api/pipelines/", headers=auth(Role.READER, scp="openid profile")).status_code == 403


def test_application_token_requires_a_role(client, issuer):
    token = issuer.token(roles=[], scp=None, azp=WORKLOAD_CLIENT_ID, idtyp="app")
    assert client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).status_code == 403


def test_workload_identity_with_operator_role_is_accepted(client, issuer):
    token = issuer.token(roles=["ContentFlow.Operator"], scp=None, azp=WORKLOAD_CLIENT_ID, idtyp="app",
                         oid="bbbbbbbb-0000-0000-0000-000000000009")
    me = client.get("/api/auth/me", headers={"Authorization": f"Bearer {token}"}).json()
    assert me["is_application"] is True
    assert me["roles"] == ["ContentFlow.Operator"]
    assert me["client_app_id"] == WORKLOAD_CLIENT_ID


def test_v1_tokens_from_sts_issuer_are_accepted(client, issuer):
    from tests.fakes import TENANT_ID
    token = issuer.token(roles=["ContentFlow.Reader"], iss=f"https://sts.windows.net/{TENANT_ID}/", aud=API_CLIENT_ID)
    assert client.get("/api/pipelines/", headers={"Authorization": f"Bearer {token}"}).status_code == 200


def test_unknown_roles_are_ignored(client, auth):
    response = client.get("/api/pipelines/", headers=auth("ContentFlow.SuperUser", "Directory.ReadWrite.All"))
    assert response.status_code == 403


@pytest.mark.parametrize("method, path, allowed, denied", [
    ("GET", "/api/pipelines/", [Role.READER, Role.OPERATOR, Role.AUTHOR, Role.APPROVER, Role.ADMIN], []),
    ("POST", "/api/pipelines/", [Role.AUTHOR, Role.ADMIN], [Role.READER, Role.OPERATOR, Role.APPROVER]),
    ("DELETE", "/api/pipelines/p1", [Role.ADMIN], [Role.READER, Role.OPERATOR, Role.AUTHOR, Role.APPROVER]),
    ("POST", "/api/pipelines/p1/approve", [Role.APPROVER, Role.ADMIN], [Role.READER, Role.OPERATOR, Role.AUTHOR]),
    ("POST", "/api/pipelines/p1/execute", [Role.OPERATOR, Role.ADMIN], [Role.READER, Role.AUTHOR, Role.APPROVER]),
    ("GET", "/api/health/", [Role.READER, Role.ADMIN], [Role.OPERATOR, Role.AUTHOR]),
    ("DELETE", "/api/vaults/v1", [Role.ADMIN], [Role.READER, Role.AUTHOR, Role.OPERATOR]),
])
def test_role_enforcement(client, auth, method, path, allowed, denied):
    body = {"name": "n", "yaml": SAMPLE_PIPELINE} if path == "/api/pipelines/" else {"revision": 1} if path.endswith("approve") else {}
    for role in denied:
        assert client.request(method, path, headers=auth(role), json=body).status_code == 403, (role, method, path)
    for role in allowed:
        assert client.request(method, path, headers=auth(role), json=body).status_code != 403, (role, method, path)


def test_cors_allows_only_configured_origin_without_credentials(client):
    preflight = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "authorization,content-type"}
    allowed = client.options("/api/pipelines/", headers={"Origin": ALLOWED_ORIGIN, **preflight})
    assert allowed.status_code == 200
    assert allowed.headers["access-control-allow-origin"] == ALLOWED_ORIGIN
    assert "access-control-allow-credentials" not in allowed.headers

    denied = client.options("/api/pipelines/", headers={"Origin": "https://evil.example", **preflight})
    assert denied.status_code == 400
    assert "access-control-allow-origin" not in denied.headers

    simple = client.get("/healthz", headers={"Origin": "https://evil.example"})
    assert "access-control-allow-origin" not in simple.headers


def test_wildcard_cors_origins_are_dropped():
    settings = AppSettings(load_external=False, CORS_ALLOW_ORIGINS=["*", "https://ok.example/", "null"])
    assert settings.CORS_ALLOW_ORIGINS == ["https://ok.example"]
    assert AppSettings(load_external=False).CORS_ALLOW_CREDENTIALS is False


def test_request_body_limit(client, auth):
    big = {"name": "n", "yaml": "x" * 70_000}
    assert client.post("/api/pipelines/", headers=auth(Role.AUTHOR), json=big).status_code == 413


def test_validation_errors_do_not_echo_input(client, auth):
    response = client.post("/api/pipelines/", headers=auth(Role.AUTHOR), json={"name": 123, "yaml": None, "api_key": "sk-secret-value"})
    assert response.status_code == 422
    assert "sk-secret-value" not in response.text
    assert "input" not in response.json()["detail"][0]


def test_unhandled_errors_return_generic_message(client, auth, cosmos, monkeypatch):
    async def boom(*args, **kwargs):
        raise RuntimeError("connection string AccountKey=supersecret leaked")

    monkeypatch.setattr(cosmos, "list_all", boom)
    response = client.get("/api/pipelines/", headers=auth(Role.READER))
    assert response.status_code == 500
    assert "supersecret" not in response.text
    assert response.json()["detail"] == "Internal server error"
    assert response.json()["correlation_id"]


def test_security_headers(client, auth):
    response = client.get("/api/auth/me", headers=auth(Role.READER))
    for header in ("x-content-type-options", "x-frame-options", "strict-transport-security",
                   "content-security-policy", "x-correlation-id"):
        assert header in response.headers


def test_caller_identity_is_exposed_for_ui(client, auth):
    me = client.get("/api/auth/me", headers=auth(Role.AUTHOR, Role.OPERATOR, oid="cccccccc-0000-0000-0000-000000000003")).json()
    assert me["object_id"] == "cccccccc-0000-0000-0000-000000000003"
    assert me["roles"] == ["ContentFlow.Author", "ContentFlow.Operator"]
    assert me["client_app_id"] == SPA_CLIENT_ID
    assert me["features"]["pipeline_approval_required"] is True


def test_failed_authentication_is_rate_limited(client, monkeypatch):
    from app.core import auth as auth_module
    from app.core.rate_limit import RateLimiter
    monkeypatch.setattr(auth_module, "_auth_failure_limiter", RateLimiter())
    monkeypatch.setattr(auth_module.get_settings(), "RATE_LIMIT_AUTH_FAILURES_PER_MINUTE", 3)
    codes = [client.get("/api/pipelines/", headers={"Authorization": "Bearer x"}).status_code for _ in range(5)]
    assert codes[:3] == [401, 401, 401]
    assert codes[3:] == [429, 429]


def test_execute_is_rate_limited_per_caller(client, auth, monkeypatch):
    from app.settings import get_settings
    monkeypatch.setattr(get_settings(), "RATE_LIMIT_EXECUTE_PER_MINUTE", 2)
    headers = auth(Role.OPERATOR, oid="dddddddd-0000-0000-0000-000000000004")
    codes = [client.post("/api/pipelines/missing/execute", headers=headers, json={}).status_code for _ in range(3)]
    assert codes == [404, 404, 429]


async def test_jwks_is_fetched_on_first_use_even_right_after_process_start(issuer, monkeypatch):
    """Container clocks can start near zero; the first token must still trigger a key fetch."""
    from app.core import auth as auth_module
    from tests.conftest import LocalJwks

    monkeypatch.setattr(auth_module.time, "monotonic", lambda: 12.0)
    jwks = LocalJwks(issuer.jwks)
    key = await jwks.get_key(issuer.kid)
    assert key.key_id == issuer.kid and jwks.refreshes == 1
    with pytest.raises(auth_module.AuthenticationError):
        await jwks.get_key("unknown-kid")
    assert jwks.refreshes == 1
