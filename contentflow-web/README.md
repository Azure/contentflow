# ContentFlow web

React single-page app for building pipelines (React Flow canvas and YAML editor), using templates, approving and
executing pipelines, following executions and managing vaults. Users sign in with Microsoft Entra ID (MSAL); in Azure,
Container Apps authentication requires sign-in before the app is served.

Stack: React 19, TypeScript 6, Vite 8, Tailwind CSS 4, shadcn/ui + Radix, `@xyflow/react`, TanStack Query, Monaco
editor, MSAL React. Served by nginx with runtime configuration in `/config.js`.

> **Full documentation:** [Web UI guide](../docs/05-web-ui-guide.md) ·
> [Local development](../docs/13-local-development.md#run-the-web-app) ·
> [Configuration reference](../docs/12-configuration-reference.md#web-runtime-configuration)

## Run locally

```bash
cd contentflow-web
npm ci
VITE_API_BASE_URL=http://localhost:8090/api/ VITE_AUTH_ENABLED=false npm run dev   # http://localhost:8080
```

`VITE_AUTH_ENABLED=false` only works against an API running in development mode. To sign in against a deployed API,
set `VITE_ENTRA_TENANT_ID`, `VITE_ENTRA_CLIENT_ID` and `VITE_ENTRA_API_SCOPE` (see the
[Configuration reference](../docs/12-configuration-reference.md#web-runtime-configuration)).

## Build and check

```bash
npx tsc -b --noEmit
npm run build
npm audit
```
