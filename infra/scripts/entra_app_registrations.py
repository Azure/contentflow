#!/usr/bin/env python3
"""
Microsoft Entra app registrations for ContentFlow (azd hooks; idempotent).

preprovision
    Creates or updates:
    - the API app registration ``contentflow-api-<env>``: app roles (Reader, Operator, Author,
      Approver, Admin), the delegated ``user_impersonation`` scope, v2 access tokens, identifier URI
      ``api://<appId>``, and a service principal that requires role assignment;
    - the web single-page-app registration ``contentflow-web-<env>``, pre-authorized for the API
      scope so users are not prompted for consent.
    Assigns the deploying user the roles in ``ENTRA_DEPLOYER_ROLES`` (default ``ContentFlow.Admin``)
    and stores ``ENTRA_TENANT_ID``, ``ENTRA_API_CLIENT_ID``, ``ENTRA_WEB_CLIENT_ID`` and
    ``ENTRA_API_SCOPE`` in the azd environment.

postprovision
    Registers the deployed web app origin (``WEB_ENDPOINT``) as an SPA redirect URI and, when Container
    Apps authentication is enabled (``ENABLE_CONTAINER_APPS_AUTH``, default true), the EasyAuth callback
    ``<web>/.auth/login/aad/callback`` as a web redirect URI with ID token issuance (no client secret).

Set ``ENTRA_SETUP=false`` to manage the registrations yourself; ``ENTRA_API_CLIENT_ID`` and
``ENTRA_WEB_CLIENT_ID`` must then be set in the azd environment.
"""

import json
import os
import subprocess
import sys
from urllib.parse import quote

SCOPE_ID = "191b280e-1fa6-48f1-a15d-c0f79b9ccbef"
SCOPE_VALUE = "user_impersonation"
APP_ROLES = [
    ("65e1242d-260c-40de-98ae-7a51dcc8edbd", "ContentFlow.Reader", "ContentFlow Reader",
     "Read pipelines (credentials redacted), the executor catalog, vaults and all executions."),
    ("58e0c369-22f9-450b-8276-0f4bb420d269", "ContentFlow.Operator", "ContentFlow Operator",
     "Execute approved pipelines and read or cancel own executions."),
    ("f20cc42b-c554-4e8f-931a-8a96cd9ca508", "ContentFlow.Author", "ContentFlow Author",
     "Create and update pipelines and vaults."),
    ("46d255ca-da72-4f6f-ac72-60f2376e1167", "ContentFlow.Approver", "ContentFlow Approver",
     "Approve pipeline revisions for execution (cannot approve own revisions)."),
    ("f0eff0f1-cf7b-4c5a-9b4d-e734f9bab1da", "ContentFlow.Admin", "ContentFlow Admin",
     "All ContentFlow operations, including deletion."),
]
LOCAL_REDIRECT_URIS = ["http://localhost:8080", "http://localhost:5173"]


def log(message: str) -> None:
    print(f"[entra] {message}", flush=True)


def az(*args: str):
    result = subprocess.run(["az", *args, "-o", "json"], capture_output=True, text=True)
    if result.returncode != 0:
        raise RuntimeError(f"az {' '.join(args[:2])} failed: {result.stderr.strip()}")
    return json.loads(result.stdout) if result.stdout.strip() else None


def graph(method: str, path: str, body=None):
    args = ["rest", "--method", method, "--url", f"https://graph.microsoft.com/v1.0{path}",
            "--headers", "Content-Type=application/json"]
    if body is not None:
        args += ["--body", json.dumps(body)]
    return az(*args)


def odata_filter(expression: str) -> str:
    return "?$filter=" + quote(expression, safe="'")


def azd_env_set(key: str, value: str) -> None:
    subprocess.run(["azd", "env", "set", key, value], check=True, capture_output=True)
    os.environ[key] = value


def find_application(app_id: str, display_name: str):
    if app_id:
        found = graph("GET", "/applications" + odata_filter(f"appId eq '{app_id}'"))["value"]
        if found:
            return found[0]
        raise RuntimeError(f"Application with client id {app_id} was not found in this tenant")
    found = graph("GET", "/applications" + odata_filter(f"displayName eq '{display_name}'"))["value"]
    return found[0] if found else None


def ensure_application(app_id: str, display_name: str) -> dict:
    app = find_application(app_id, display_name)
    if app:
        log(f"Using app registration {app['displayName']} ({app['appId']})")
        return app
    app = graph("POST", "/applications", {"displayName": display_name, "signInAudience": "AzureADMyOrg"})
    log(f"Created app registration {display_name} ({app['appId']})")
    return app


def ensure_service_principal(app_id: str) -> dict:
    found = graph("GET", "/servicePrincipals" + odata_filter(f"appId eq '{app_id}'"))["value"]
    if found:
        return found[0]
    log(f"Creating service principal for {app_id}")
    return graph("POST", "/servicePrincipals", {"appId": app_id})


def api_definition(web_app_id: str = "") -> dict:
    return {
        "requestedAccessTokenVersion": 2,
        "oauth2PermissionScopes": [{
            "id": SCOPE_ID,
            "value": SCOPE_VALUE,
            "type": "User",
            "isEnabled": True,
            "adminConsentDisplayName": "Access the ContentFlow API",
            "adminConsentDescription": "Allows the app to call the ContentFlow API as the signed-in user.",
            "userConsentDisplayName": "Access the ContentFlow API",
            "userConsentDescription": "Allows the app to call the ContentFlow API on your behalf.",
        }],
        "preAuthorizedApplications": [{"appId": web_app_id, "delegatedPermissionIds": [SCOPE_ID]}] if web_app_id else [],
    }


def assign_deployer_roles(api_sp: dict) -> None:
    account = az("account", "show")
    if (account.get("user") or {}).get("type") != "user":
        log("Signed in as a service principal; skipping user role assignment")
        return
    user_id = az("ad", "signed-in-user", "show")["id"]
    wanted = [r.strip() for r in os.environ.get("ENTRA_DEPLOYER_ROLES", "ContentFlow.Admin").split(",") if r.strip()]
    role_ids = {value: role_id for role_id, value, _, _ in APP_ROLES}
    existing = graph("GET", f"/servicePrincipals/{api_sp['id']}/appRoleAssignedTo")["value"]
    assigned = {a["appRoleId"] for a in existing if a.get("principalId") == user_id}
    for role in wanted:
        if role not in role_ids:
            raise RuntimeError(f"Unknown role in ENTRA_DEPLOYER_ROLES: {role}")
        if role_ids[role] in assigned:
            continue
        graph("POST", f"/servicePrincipals/{api_sp['id']}/appRoleAssignedTo",
              {"principalId": user_id, "resourceId": api_sp["id"], "appRoleId": role_ids[role]})
        log(f"Assigned {role} to the signed-in user")


def preprovision() -> None:
    tenant_id = os.environ.get("ENTRA_TENANT_ID") or az("account", "show")["tenantId"]
    azd_env_set("ENTRA_TENANT_ID", tenant_id)

    if os.environ.get("ENTRA_SETUP", "true").lower() == "false":
        missing = [k for k in ("ENTRA_API_CLIENT_ID", "ENTRA_WEB_CLIENT_ID") if not os.environ.get(k)]
        if missing:
            raise RuntimeError(f"ENTRA_SETUP=false requires {', '.join(missing)} in the azd environment")
        azd_env_set("ENTRA_API_SCOPE", f"api://{os.environ['ENTRA_API_CLIENT_ID']}/{SCOPE_VALUE}")
        log("ENTRA_SETUP=false; using existing app registrations")
        return

    env_name = os.environ.get("AZURE_ENV_NAME") or "default"
    api_app = ensure_application(os.environ.get("ENTRA_API_CLIENT_ID", ""), f"contentflow-api-{env_name}")
    web_app = ensure_application(os.environ.get("ENTRA_WEB_CLIENT_ID", ""), f"contentflow-web-{env_name}")

    existing_roles = {r["id"]: r for r in api_app.get("appRoles") or []}
    app_roles = [
        {**existing_roles.get(role_id, {}), "id": role_id, "value": value, "displayName": name,
         "description": description, "allowedMemberTypes": ["User", "Application"], "isEnabled": True}
        for role_id, value, name, description in APP_ROLES
    ]
    # The scope must exist before an application can be pre-authorized for it, so update in two steps
    graph("PATCH", f"/applications/{api_app['id']}", {
        "identifierUris": [f"api://{api_app['appId']}"],
        "appRoles": app_roles,
        "api": api_definition(),
    })
    graph("PATCH", f"/applications/{api_app['id']}", {"api": api_definition(web_app["appId"])})

    redirect_uris = sorted(set((web_app.get("spa") or {}).get("redirectUris") or []) | set(LOCAL_REDIRECT_URIS))
    graph("PATCH", f"/applications/{web_app['id']}", {
        "spa": {"redirectUris": redirect_uris},
        "requiredResourceAccess": [{
            "resourceAppId": api_app["appId"],
            "resourceAccess": [{"id": SCOPE_ID, "type": "Scope"}],
        }],
    })

    api_sp = ensure_service_principal(api_app["appId"])
    graph("PATCH", f"/servicePrincipals/{api_sp['id']}", {"appRoleAssignmentRequired": True})
    ensure_service_principal(web_app["appId"])
    assign_deployer_roles(api_sp)

    azd_env_set("ENTRA_API_CLIENT_ID", api_app["appId"])
    azd_env_set("ENTRA_WEB_CLIENT_ID", web_app["appId"])
    azd_env_set("ENTRA_API_SCOPE", f"api://{api_app['appId']}/{SCOPE_VALUE}")
    log("App registrations are ready")


def postprovision() -> None:
    web_endpoint = os.environ.get("WEB_ENDPOINT", "").rstrip("/")
    web_client_id = os.environ.get("ENTRA_WEB_CLIENT_ID", "")
    easy_auth = os.environ.get("ENABLE_CONTAINER_APPS_AUTH", "true").lower() != "false"
    easy_auth_callback = f"{web_endpoint}/.auth/login/aad/callback"
    if not web_endpoint or not web_client_id:
        log("WEB_ENDPOINT or ENTRA_WEB_CLIENT_ID not set; skipping redirect URI registration")
        return
    if os.environ.get("ENTRA_SETUP", "true").lower() == "false":
        log(f"ENTRA_SETUP=false; add {web_endpoint} as an SPA redirect URI of {web_client_id} yourself")
        if easy_auth:
            log(f"and {easy_auth_callback} as a web redirect URI with ID token issuance enabled")
        return
    web_app = find_application(web_client_id, "")
    patch = {}

    spa_uris = set((web_app.get("spa") or {}).get("redirectUris") or [])
    wanted = {web_endpoint, f"{web_endpoint}/"}
    if not wanted <= spa_uris:
        patch["spa"] = {"redirectUris": sorted(spa_uris | wanted)}

    if easy_auth:
        web = web_app.get("web") or {}
        web_uris = set(web.get("redirectUris") or [])
        implicit = web.get("implicitGrantSettings") or {}
        if easy_auth_callback not in web_uris or not implicit.get("enableIdTokenIssuance"):
            # Container Apps sign-in without a client secret uses the ID token (form_post) flow
            patch["web"] = {
                **{key: web[key] for key in ("homePageUrl", "logoutUrl") if web.get(key)},
                "redirectUris": sorted(web_uris | {easy_auth_callback}),
                "implicitGrantSettings": {
                    "enableIdTokenIssuance": True,
                    "enableAccessTokenIssuance": bool(implicit.get("enableAccessTokenIssuance")),
                },
            }

    if not patch:
        log("Web redirect URIs already registered")
        return
    graph("PATCH", f"/applications/{web_app['id']}", patch)
    log(f"Registered redirect URIs for {web_endpoint}")


if __name__ == "__main__":
    stages = {"preprovision": preprovision, "postprovision": postprovision}
    stage = sys.argv[1] if len(sys.argv) > 1 else ""
    if stage not in stages:
        sys.exit("usage: entra_app_registrations.py preprovision|postprovision")
    try:
        stages[stage]()
    except Exception as e:
        print(f"[entra] ERROR: {e}", file=sys.stderr)
        sys.exit(1)
