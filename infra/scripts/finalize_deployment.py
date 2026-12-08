#!/usr/bin/env python3
"""
Completes the first deployment of an azd environment (azd postdeploy hook; idempotent).

Before any application image exists, provisioning creates the container apps with a placeholder image,
no replicas and no health probes (APPS_USE_PLACEHOLDER_IMAGE=true). Once ``azd deploy`` has published the
images (SERVICE_<NAME>_IMAGE_NAME), this hook runs ``azd provision`` once to apply the replica counts,
health probes and the rest of the app configuration with the deployed images.
"""

import os
import subprocess
import sys


def log(message: str) -> None:
    print(f"[postdeploy] {message}", flush=True)


def main() -> None:
    if os.environ.get("APPS_USE_PLACEHOLDER_IMAGE", "false").lower() != "true":
        log("Container apps already run the deployed images; nothing to do")
        return
    services = ["API"] if os.environ.get("DEPLOYMENT_PROFILE", "full") == "api-only" else ["API", "WORKER", "WEB"]
    missing = [s for s in services if not os.environ.get(f"SERVICE_{s}_IMAGE_NAME")]
    if missing:
        log(f"Images not deployed yet for {', '.join(s.lower() for s in missing)}; run azd deploy for all services")
        return
    log("First deployment: re-provisioning to apply replicas and health probes with the deployed images")
    env_name = os.environ.get("AZURE_ENV_NAME", "")
    subprocess.run(["azd", "provision", "--no-prompt", *(["-e", env_name] if env_name else [])], check=True)


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        print(f"[postdeploy] ERROR: azd provision failed ({e.returncode})", file=sys.stderr)
        sys.exit(1)
