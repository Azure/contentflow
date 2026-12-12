# Web API client

TypeScript client used by the web app to call the ContentFlow API (`apiClient.ts`, typed models in `apiTypes.ts`).
Requests carry an MSAL access token for the API scope; the execution event stream uses an authenticated `fetch`
stream.

> **Documentation:** [API reference](../../../../docs/09-api-reference.md) — endpoints, roles, request and response
> models, the execution contract and errors.
