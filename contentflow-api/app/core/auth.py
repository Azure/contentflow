"""
Microsoft Entra ID authentication and app-role authorization for the ContentFlow API.

Every API route, except the anonymous liveness/readiness probes, requires an Entra access token
issued for this API. A token is accepted only when:

- its RS256 signature verifies against the tenant's published signing keys;
- the issuer and ``tid`` claim match ``AUTH_TENANT_ID``;
- the audience is one of ``AUTH_AUDIENCES`` (``api://<api-client-id>`` or the client id);
- it is within its validity period (60 seconds clock skew);
- delegated (user) tokens carry ``AUTH_REQUIRED_SCOPE``; application tokens carry an app role;
- the calling client application (``azp``/``appid``) is in ``AUTH_ALLOWED_CLIENT_APP_IDS`` when set.

Authorization is based on the app roles in the ``roles`` claim (see ``Role``).
"""

import asyncio
import logging
import time
from dataclasses import dataclass
from enum import Enum
from typing import Any, Optional

import httpx
import jwt
from fastapi import Depends, HTTPException, Request, status

from app.core.audit import audit
from app.core.rate_limit import RateLimiter, client_ip
from app.settings import get_settings

logger = logging.getLogger("contentflow.api.core.auth")


class Role(str, Enum):
    """Application roles defined on the API app registration."""

    READER = "ContentFlow.Reader"        # read pipelines (redacted), catalog, vaults and all executions
    OPERATOR = "ContentFlow.Operator"    # execute approved pipelines; read/cancel own executions
    AUTHOR = "ContentFlow.Author"        # create and update pipelines and vaults
    APPROVER = "ContentFlow.Approver"    # approve pipeline revisions for execution
    ADMIN = "ContentFlow.Admin"          # all operations, including delete


KNOWN_ROLES = frozenset(role.value for role in Role)


@dataclass(frozen=True)
class Principal:
    """The authenticated caller."""

    object_id: str
    tenant_id: str
    client_app_id: str
    display_name: Optional[str]
    roles: frozenset
    scopes: frozenset
    is_application: bool

    def has_role(self, *roles: Role | str) -> bool:
        if Role.ADMIN.value in self.roles:
            return True
        return any((r.value if isinstance(r, Role) else r) in self.roles for r in roles)

    def as_record(self) -> dict[str, Any]:
        """Immutable caller identity recorded on pipelines and executions."""
        return {
            "object_id": self.object_id,
            "tenant_id": self.tenant_id,
            "client_app_id": self.client_app_id,
            "display_name": self.display_name,
            "is_application": self.is_application,
            "roles": sorted(self.roles),
        }


class AuthenticationError(Exception):
    """The token is missing or invalid (401)."""


class AuthorizationError(Exception):
    """The token is valid but the caller is not permitted (403)."""


class _JwksCache:
    """Signing keys for the tenant, refreshed hourly and at most every 5 minutes on unknown key ids."""

    def __init__(self, jwks_uri: str, ttl_seconds: int = 3600, min_refresh_seconds: int = 300):
        self._jwks_uri = jwks_uri
        self._ttl = ttl_seconds
        self._min_refresh = min_refresh_seconds
        self._keys: dict[str, jwt.PyJWK] = {}
        self._fetched_at: Optional[float] = None
        self._lock = asyncio.Lock()

    def _needs_refresh(self, kid: str) -> bool:
        if self._fetched_at is None:
            return True
        age = time.monotonic() - self._fetched_at
        if age > self._ttl:
            return True
        # Unknown key ids (e.g. after key rollover) trigger at most one fetch per refresh interval
        return kid not in self._keys and age >= self._min_refresh

    async def get_key(self, kid: str) -> jwt.PyJWK:
        if self._needs_refresh(kid):
            async with self._lock:
                if self._needs_refresh(kid):
                    await self._refresh()
        key = self._keys.get(kid)
        if key is None:
            raise AuthenticationError("Unknown signing key")
        return key

    async def _refresh(self) -> None:
        async with httpx.AsyncClient(timeout=10) as client:
            response = await client.get(self._jwks_uri)
            response.raise_for_status()
            data = response.json()
        keys = {}
        for jwk in data.get("keys", []):
            try:
                key = jwt.PyJWK.from_dict(jwk)
            except jwt.PyJWTError:
                continue
            if key.key_id:
                keys[key.key_id] = key
        self._keys = keys
        self._fetched_at = time.monotonic()
        logger.info(f"Loaded {len(keys)} Entra signing keys")


class EntraTokenValidator:
    """Validates Entra access tokens issued for this API."""

    def __init__(self, tenant_id: str, audiences: list[str], allowed_client_app_ids: list[str],
                 required_scope: str, authority_host: str = "https://login.microsoftonline.com",
                 jwks: Optional[_JwksCache] = None):
        authority_host = authority_host.rstrip("/")
        self.tenant_id = tenant_id
        self.audiences = audiences
        self.allowed_client_app_ids = {a.lower() for a in allowed_client_app_ids}
        self.required_scope = required_scope
        self.issuers = [f"{authority_host}/{tenant_id}/v2.0", f"https://sts.windows.net/{tenant_id}/"]
        self.jwks = jwks or _JwksCache(f"{authority_host}/{tenant_id}/discovery/v2.0/keys")

    async def validate(self, token: str) -> Principal:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as e:
            raise AuthenticationError("Malformed token") from e
        if header.get("alg") != "RS256" or not header.get("kid"):
            raise AuthenticationError("Unsupported token")

        key = await self.jwks.get_key(header["kid"])
        try:
            claims = jwt.decode(
                token,
                key=key.key,
                algorithms=["RS256"],
                audience=self.audiences,
                issuer=self.issuers,
                leeway=60,
                options={"require": ["exp", "iat", "iss", "aud", "tid", "oid"]},
            )
        except jwt.ExpiredSignatureError as e:
            raise AuthenticationError("Token expired") from e
        except jwt.PyJWTError as e:
            raise AuthenticationError("Invalid token") from e

        if claims.get("tid") != self.tenant_id:
            raise AuthenticationError("Token issued for another tenant")

        client_app_id = str(claims.get("azp") or claims.get("appid") or "")
        if self.allowed_client_app_ids and client_app_id.lower() not in self.allowed_client_app_ids:
            raise AuthorizationError("Client application is not approved to call this API")

        scopes = frozenset(str(claims.get("scp", "")).split())
        roles = frozenset(r for r in claims.get("roles", []) or [] if r in KNOWN_ROLES)
        is_application = claims.get("idtyp") == "app" or not scopes
        if is_application:
            if not roles:
                raise AuthorizationError("Application token carries no ContentFlow role")
        elif self.required_scope and self.required_scope not in scopes:
            raise AuthorizationError("Token is missing the required scope")

        return Principal(
            object_id=str(claims["oid"]),
            tenant_id=str(claims["tid"]),
            client_app_id=client_app_id,
            display_name=claims.get("preferred_username") or claims.get("upn") or claims.get("name"),
            roles=roles,
            scopes=scopes,
            is_application=is_application,
        )


_validator: Optional[EntraTokenValidator] = None
_auth_failure_limiter = RateLimiter()
_caller_limiter = RateLimiter()
_route_limiters: dict[str, RateLimiter] = {}

DEVELOPMENT_PRINCIPAL = Principal(
    object_id="00000000-0000-0000-0000-000000000000",
    tenant_id="development",
    client_app_id="development",
    display_name="local-development",
    roles=frozenset({Role.ADMIN.value}),
    scopes=frozenset(),
    is_application=False,
)


def get_token_validator() -> EntraTokenValidator:
    global _validator
    if _validator is None:
        settings = get_settings()
        _validator = EntraTokenValidator(
            tenant_id=settings.AUTH_TENANT_ID,
            audiences=settings.AUTH_AUDIENCES,
            allowed_client_app_ids=settings.AUTH_ALLOWED_CLIENT_APP_IDS,
            required_scope=settings.AUTH_REQUIRED_SCOPE,
            authority_host=settings.AUTH_AUTHORITY_HOST,
        )
    return _validator


def set_token_validator(validator: Optional[EntraTokenValidator]) -> None:
    """Replace the validator (tests)."""
    global _validator
    _validator = validator


def _unauthorized(error: str, description: str) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Authentication required",
        headers={"WWW-Authenticate": f'Bearer error="{error}", error_description="{description}"'},
    )


def _too_many_requests(detail: str, limiter: RateLimiter) -> HTTPException:
    return HTTPException(status_code=status.HTTP_429_TOO_MANY_REQUESTS, detail=detail,
                         headers={"Retry-After": str(limiter.retry_after())})


def _register_auth_failure(request: Request) -> None:
    settings = get_settings()
    if not _auth_failure_limiter.hit(f"authfail:{client_ip(request)}", settings.RATE_LIMIT_AUTH_FAILURES_PER_MINUTE):
        raise _too_many_requests("Too many failed authentication attempts", _auth_failure_limiter)


def _enforce_caller_rate_limit(principal: Principal) -> None:
    """Per-caller budget across all authenticated routes (RATE_LIMIT_PER_MINUTE, per replica)."""
    if not _caller_limiter.hit(f"caller:{principal.object_id}", get_settings().RATE_LIMIT_PER_MINUTE):
        raise _too_many_requests("Rate limit exceeded", _caller_limiter)


async def get_current_principal(request: Request) -> Principal:
    """Authenticate the request, apply the per-caller rate limit and return the caller."""
    settings = get_settings()
    if not settings.AUTH_ENABLED:
        if not settings.is_development:
            raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Authentication is not configured")
        request.state.principal = DEVELOPMENT_PRINCIPAL
        _enforce_caller_rate_limit(DEVELOPMENT_PRINCIPAL)
        return DEVELOPMENT_PRINCIPAL

    scheme, _, token = request.headers.get("Authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        _register_auth_failure(request)
        raise _unauthorized("invalid_request", "Bearer token required")

    try:
        principal = await get_token_validator().validate(token.strip())
    except AuthenticationError as e:
        _register_auth_failure(request)
        audit("authentication.failed", None, outcome="failure", reason=str(e), client_ip=client_ip(request))
        raise _unauthorized("invalid_token", str(e))
    except AuthorizationError as e:
        audit("authorization.denied", None, outcome="failure", reason=str(e), client_ip=client_ip(request))
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(e))
    except (httpx.HTTPError, ValueError) as e:
        logger.error(f"Unable to validate token: {type(e).__name__}")
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Token validation unavailable")

    request.state.principal = principal
    _enforce_caller_rate_limit(principal)
    return principal


def require_roles(*roles: Role):
    """Dependency that requires the caller to hold at least one of the given roles."""

    async def _require(request: Request, principal: Principal = Depends(get_current_principal)) -> Principal:
        if not principal.has_role(*roles):
            audit("authorization.denied", principal, outcome="failure",
                  required_roles=[r.value for r in roles], path=request.url.path, method=request.method)
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient permissions")
        return principal

    return _require


def rate_limited(bucket: str, limit_setting: str):
    """Dependency that applies an additional per-caller request budget per minute to a route."""

    async def _limit(principal: Principal = Depends(get_current_principal)) -> Principal:
        limiter = _route_limiters.setdefault(bucket, RateLimiter())
        limit = int(getattr(get_settings(), limit_setting))
        if not limiter.hit(f"{bucket}:{principal.object_id}", limit):
            raise _too_many_requests("Rate limit exceeded", limiter)
        return principal

    return _limit
