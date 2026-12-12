#!/usr/bin/env python3
"""
Deployment prerequisites for ContentFlow (azd preprovision hook; idempotent).

- Validates DEPLOYMENT_MODE (basic | private) and the private networking inputs.
- Private mode with a created hub and jumpbox: generates JUMPBOX_ADMIN_PASSWORD into the azd
  environment when it is not set (read it with ``azd env get-value JUMPBOX_ADMIN_PASSWORD``).
- Clears SERVICE_<NAME>_IMAGE_NAME when the environment has no deployed registry (torn down with ``azd down``, or not yet
  provisioned): the images were deleted with the registry, so the apps start from the placeholder until ``azd deploy``.
- Pins the azd environment to the infrastructure provider selected in azure.yaml (bicep or terraform) on its first
  provision (INFRA_PROVIDER), and stops when azure.yaml later selects the other provider, so an environment is never
  deployed a second time by the other provider.
"""

import os
import re
import secrets
import string
import subprocess
import sys
from pathlib import Path

MODES = ("basic", "private")
HUB_MODES = ("create", "existing", "none")
VNET_ID = re.compile(r"^/subscriptions/[^/]+/resourceGroups/[^/]+/providers/Microsoft\.Network/virtualNetworks/[^/]+$", re.I)
RG_ID = re.compile(r"^/subscriptions/[^/]+/resourceGroups/[^/]+$", re.I)
PASSWORD_SYMBOLS = "!@#%^*-_=+"
PROVIDERS = ("bicep", "terraform")
AZURE_YAML = Path(__file__).resolve().parents[2] / "azure.yaml"


def log(message: str) -> None:
    print(f"[prereqs] {message}", flush=True)


def env(name: str, default: str = "") -> str:
    return os.environ.get(name, default).strip()


def flag(name: str, default: bool) -> bool:
    value = env(name)
    return default if not value else value.lower() == "true"


def azd_env_set(key: str, value: str) -> None:
    subprocess.run(["azd", "env", "set", key, value], check=True, capture_output=True)
    os.environ[key] = value


def generate_password(length: int = 24) -> str:
    alphabet = string.ascii_letters + string.digits + PASSWORD_SYMBOLS
    while True:
        password = "".join(secrets.choice(alphabet) for _ in range(length))
        if (any(c.islower() for c in password) and any(c.isupper() for c in password)
                and any(c.isdigit() for c in password) and any(c in PASSWORD_SYMBOLS for c in password)):
            return password


def selected_provider() -> str:
    """The infra.provider value in azure.yaml (azd's default is bicep)."""
    text = AZURE_YAML.read_text(encoding="utf-8")
    block = re.search(r"^infra:[ \t]*\n((?:[ \t]+.*\n?)*)", text, re.M)
    provider = re.search(r"^[ \t]+provider:[ \t]*['\"]?([A-Za-z]+)", block.group(1), re.M) if block else None
    return provider.group(1).lower() if provider else "bicep"


def check_provider() -> str | None:
    """Pins the environment to its provider. Returns an error message on a mismatch."""
    provider = selected_provider()
    if provider not in PROVIDERS:
        return f"azure.yaml infra.provider must be bicep or terraform (got '{provider}')"
    pinned = env("INFRA_PROVIDER").lower()
    if not pinned:
        # Environments provisioned before Terraform support existed were deployed with Bicep
        pinned = "bicep" if env("AZURE_CONTAINER_REGISTRY_NAME") else provider
        azd_env_set("INFRA_PROVIDER", pinned)
    if pinned != provider:
        return (f"azd environment '{env('AZURE_ENV_NAME')}' is deployed with {pinned}, but azure.yaml selects {provider}. "
                f"Set infra.provider: {pinned} and infra.path: infra/{pinned} in azure.yaml, or use a new azd "
                f"environment (azd env new) for {provider}.")
    log(f"Infrastructure provider: {provider}")
    return None


def clear_stale_images() -> None:
    """After ``azd down`` the registry output is gone but the image names remain; they'd point at deleted images."""
    if env("AZURE_CONTAINER_REGISTRY_ENDPOINT"):
        return
    for service in ("API", "WORKER", "WEB"):
        key = f"SERVICE_{service}_IMAGE_NAME"
        if env(key):
            azd_env_set(key, "")
            log(f"Cleared {key}: the environment has no deployed registry; azd deploy builds the image again")


def validate() -> list[str]:
    errors = []
    mode = env("DEPLOYMENT_MODE", "basic") or "basic"
    if mode == "ailz-integrated":
        errors.append("DEPLOYMENT_MODE=ailz-integrated was replaced by DEPLOYMENT_MODE=private "
                      "(set HUB_MODE=existing and EXISTING_HUB_VNET_RESOURCE_ID to reuse a landing zone hub)")
        return errors
    if mode not in MODES:
        errors.append(f"DEPLOYMENT_MODE must be one of {', '.join(MODES)} (got '{mode}')")
        return errors

    vnet_id = env("EXISTING_VNET_RESOURCE_ID")
    if vnet_id and not VNET_ID.match(vnet_id):
        errors.append("EXISTING_VNET_RESOURCE_ID must be a virtual network resource ID")

    if mode != "private":
        return errors

    hub_mode = env("HUB_MODE", "create") or "create"
    if hub_mode not in HUB_MODES:
        errors.append(f"HUB_MODE must be one of {', '.join(HUB_MODES)} (got '{hub_mode}')")
    hub_id = env("EXISTING_HUB_VNET_RESOURCE_ID")
    if hub_mode == "existing" and not hub_id:
        errors.append("HUB_MODE=existing requires EXISTING_HUB_VNET_RESOURCE_ID")
    if hub_id and not VNET_ID.match(hub_id):
        errors.append("EXISTING_HUB_VNET_RESOURCE_ID must be a virtual network resource ID")
    zones_rg = env("EXISTING_PRIVATE_DNS_ZONES_RESOURCE_GROUP_ID")
    if zones_rg and not RG_ID.match(zones_rg):
        errors.append("EXISTING_PRIVATE_DNS_ZONES_RESOURCE_GROUP_ID must be a resource group ID")
    return errors


def main() -> None:
    errors = validate()
    if not errors:
        provider_error = check_provider()
        if provider_error:
            errors.append(provider_error)
    if errors:
        for error in errors:
            print(f"[prereqs] ERROR: {error}", file=sys.stderr)
        sys.exit(1)

    clear_stale_images()
    mode = env("DEPLOYMENT_MODE", "basic") or "basic"
    hub_mode = env("HUB_MODE", "create") or "create"
    log(f"Deployment mode: {mode}" + (f", hub: {hub_mode}" if mode == "private" else ""))
    if flag("ENABLE_ZONE_REDUNDANCY", False):
        log("Zone redundancy is enabled (the Container Apps environment, Cosmos DB and Storage "
            "redundancy cannot be changed after creation)")

    if mode == "private" and hub_mode == "create" and flag("DEPLOY_JUMPBOX", True):
        if env("JUMPBOX_ADMIN_PASSWORD"):
            log("Using the existing JUMPBOX_ADMIN_PASSWORD")
        else:
            azd_env_set("JUMPBOX_ADMIN_PASSWORD", generate_password())
            log("Generated JUMPBOX_ADMIN_PASSWORD (azd env get-value JUMPBOX_ADMIN_PASSWORD)")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        print(f"[prereqs] ERROR: {e}", file=sys.stderr)
        sys.exit(1)
