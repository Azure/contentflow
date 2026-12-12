# Web UI guide

This guide shows how to use the ContentFlow web app. It covers signing in, building a pipeline from a template or
from scratch, configuring executors, the YAML view, saving revisions, approving pipelines, executing them with your
own documents and parameters, reading the results, and running vaults. It also explains what each role sees, the
error messages you'll meet, and the remaining limitations to plan around when you demo or roll out ContentFlow.

All screenshots come from a real basic-mode deployment, captured with a local web app and API in development mode
(see [Run the UI locally](#run-the-ui-locally)). Lists are filtered to the demo objects, and storage account names
are replaced with `<storage-account>`. Numbered callouts are explained under each screenshot.

## Contents

- [At a glance](#at-a-glance)
- [Runtime configuration and sign-in](#runtime-configuration-and-sign-in)
- [Navigation and the home page](#navigation-and-the-home-page)
- [Start from a template](#start-from-a-template)
- [Build and edit a pipeline](#build-and-edit-a-pipeline)
- [Save a pipeline (revisions)](#save-a-pipeline-revisions)
- [Approve a revision](#approve-a-revision)
- [Execute and follow an execution](#execute-and-follow-an-execution)
- [Review results, history, outputs and events](#review-results-history-outputs-and-events)
- [Load or delete a pipeline](#load-or-delete-a-pipeline)
- [Vaults: continuous processing](#vaults-continuous-processing)
- [Knowledge graph (preview)](#knowledge-graph-preview)
- [What each role can do](#what-each-role-can-do)
- [Notifications and errors](#notifications-and-errors)
- [Tips](#tips)
- [Known issues and limitations](#known-issues-and-limitations)
- [Run the UI locally](#run-the-ui-locally)
- [Related documents](#related-documents)

## At a glance

The web app ([`contentflow-web`](../contentflow-web/)) is a React single-page application served by nginx from its own
Container App. It holds no data and no secrets. Every screen reads from and writes to the
[REST API](09-api-reference.md) with the signed-in user's Microsoft Entra access token, so the API's role checks
and governance rules apply to the UI exactly as they apply to any other client.

| Screen | Route | What you do there | API calls |
|---|---|---|---|
| Home | `/` or `/?view=home` | See pipelines and vaults, open one | `GET /api/pipelines/`, `GET /api/vaults/` |
| Pipeline builder | `/?view=pipeline[&pipeline=<id>]` | Build on a canvas or in YAML, save, approve, execute, view executions and results | pipelines, executors, executions, content |
| Templates | `/templates` | Browse built-in templates and open one in the builder | none (templates ship in the web bundle) |
| Vaults | `/?view=vaults[&vaultId=<id>]` | Create vaults, upload documents, monitor crawls and processing | vaults, vault content, vault executions, crawl checkpoints |
| Knowledge graph (preview) | `/?view=graph` | Explore built-in sample graphs (labelled preview) | none |

The routes are deep-linkable. For example, `/?view=pipeline&pipeline=<pipeline-id>` opens a saved pipeline in the
builder, which is handy for demo scripts and runbooks.

## Runtime configuration and sign-in

### Runtime configuration (`/config.js`)

One web image serves every environment. It runs the unprivileged nginx image (`nginxinc/nginx-unprivileged`, user
101, port 8080). When the container starts,
[`docker/15-contentflow-config.envsh`](../contentflow-web/docker/15-contentflow-config.envsh) writes the runtime
configuration (`window.__CONTENTFLOW_CONFIG__`) from the container's environment variables to a directory owned by
the nginx user (`/usr/share/nginx/runtime`, served as `/config.js`, never cached), and renders the nginx
Content-Security-Policy with the API origin and the Entra authority. The web root itself stays read-only.

Everything the browser loads (scripts, styles, the Monaco YAML editor and its web worker, and the Inter and Space
Grotesk fonts) is bundled into the image. The Content-Security-Policy therefore allows only the app's own origin, the
API origin and the Entra authority host:

```text
default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; font-src 'self' data:; img-src 'self' data:;
connect-src 'self' <api-origin> <authority-host>; frame-src <authority-host>; worker-src 'self'; object-src 'none';
base-uri 'self'; form-action 'self' <authority-host>; frame-ancestors 'none'
```

The UI works without internet egress (for example from a private-mode jumpbox), as long as the browser can reach the
web app, the API and Microsoft Entra ID.

| `config.js` key | Container variable | Local (Vite) variable | Purpose |
|---|---|---|---|
| `apiBaseUrl` | `API_BASE_URL` | `VITE_API_BASE_URL` | API base URL, for example `https://<api-host>/api/` |
| `authEnabled` | `AUTH_ENABLED` | `VITE_AUTH_ENABLED` | Sign-in on unless set to `false` (development only) |
| `tenantId` | `ENTRA_TENANT_ID` | `VITE_ENTRA_TENANT_ID` | Tenant that issues tokens |
| `clientId` | `ENTRA_CLIENT_ID` | `VITE_ENTRA_CLIENT_ID` | Web (SPA) app registration |
| `apiScope` | `ENTRA_API_SCOPE` | `VITE_ENTRA_API_SCOPE` | `api://<api-client-id>/user_impersonation` |
| `authorityHost` | `ENTRA_AUTHORITY_HOST` | `VITE_ENTRA_AUTHORITY_HOST` | Default `https://login.microsoftonline.com` |

The deployment ([`infra/bicep/main.bicep`](../infra/bicep/main.bicep)) sets these variables on the web Container App.
A non-empty `config.js` value wins over the `VITE_*` value. Full details are in the
[Configuration reference](12-configuration-reference.md#web-runtime-configuration).

### The sign-in experience

In a deployed environment, users pass two sign-in layers. The first is platform-enforced and the second gets the
token the API needs.

```mermaid
sequenceDiagram
    actor User
    participant EA as Container Apps authentication (web)
    participant Entra as Microsoft Entra ID
    participant SPA as ContentFlow web (MSAL)
    participant API as ContentFlow API

    User->>EA: Open the web URL
    EA->>Entra: Redirect to sign-in (unauthenticated requests)
    Entra-->>EA: ID token (callback /.auth/login/aad/callback)
    EA-->>User: Serve the SPA
    User->>SPA: "Sign in" (or an existing MSAL session)
    SPA->>Entra: Authorization code + PKCE for api://<api-client-id>/user_impersonation
    Entra-->>SPA: Access token (kept in sessionStorage by MSAL)
    SPA->>API: Every call with Authorization: Bearer <token>
    API-->>SPA: Data filtered by the caller's app roles
```

1. **Container Apps authentication (EasyAuth).** With `ENABLE_CONTAINER_APPS_AUTH=true` (the default), the web
   Container App redirects any unauthenticated request to Microsoft Entra sign-in before nginx serves a single file.
   The token store is off, so no session tokens are kept on the platform. Users see the standard Microsoft sign-in
   page for their organization. See [Container Apps authentication](03-deployment-guide.md#container-apps-authentication).
2. **MSAL in the app.** The SPA then needs a delegated token for the API. If MSAL has no signed-in account for the
   tab, the app shows the card below. **Sign in** starts an MSAL redirect sign-in with the API scope. Because the web
   registration is pre-authorized for the scope, users aren't asked for consent. Tokens stay in MSAL's
   `sessionStorage` cache and are cleared when the tab closes.

![Sign-in card shown before MSAL has an account](images/ui/sign-in.png)

If `tenantId`, `clientId` or `apiScope` is missing while sign-in is enabled, the app shows **Sign-in is not configured**
("This deployment is missing its Microsoft Entra settings") instead of the card. Check the web Container App's
environment variables.

When signed in, the navigation bar shows the user's display name and roles (for example
`(Author, Operator)`, or `(no role)` when none is assigned) and a sign-out button. The roles come from
`GET /api/auth/me`, which also returns the deployment's governance flags (`features`) and request limits (`limits`:
upload size and count, maximum documents per execution). The UI uses them to show, enable or disable actions and to
check uploads before sending them (see [What each role can do](#what-each-role-can-do)). With sign-in disabled for
local development, the user menu isn't shown.

> [!NOTE]
> A user who signs in successfully but has **no ContentFlow app role** can open the app, but every list fails with
> `403`, so the home page shows *Failed to load pipelines*. Assign at least `ContentFlow.Reader`. See
> [Give users and workloads access](03-deployment-guide.md#give-users-and-workloads-access).

## Navigation and the home page

![Home page with the workspace tables](images/ui/home.png)

1. **Navigation bar.** **Home**, **Pipeline Builder**, **Vaults**, **Templates** and **Knowledge Graph** (marked
   *Preview*). It's shown on every page, including Templates. **Vaults** is hidden when the deployment disables vaults
   (`FEATURE_VAULTS_ENABLED=false`). The user menu appears at the right end when sign-in is enabled.
2. **Available Pipelines.** Every pipeline you can read, with its last update time. Long names are truncated (hover
   for the full name).
3. **Available Vaults.** Every vault with its bound pipeline.
4. **Open.** Opens the pipeline in the builder (`/?view=pipeline&pipeline=<id>`) or the vault's executions view.
5. **System Health.** The coloured dot summarizes the API's dependency health. Click it for details.

![System Health dialog](images/ui/system-health.png)

The **System Health** dialog calls `GET /api/health/` five seconds after the page loads and then every ten minutes
(use the refresh icon to check now). It shows the API itself, Cosmos DB, App Configuration, Blob Storage, the
Storage queue and the worker engine. Expand a row to see the endpoint, response time and error. The health endpoint
requires `ContentFlow.Reader` (or Admin), so users without Reader see every dependency as *Offline*. In this
screenshot App Configuration and the worker show *Offline* only because the local API that captured it runs without
App Configuration and can't reach the worker's internal endpoint. In a deployed environment all rows should be
*Connected*.

## Start from a template

Templates are the fastest way to show value. They're defined in the web bundle
([`src/data/pipelineTemplates.ts`](../contentflow-web/src/data/pipelineTemplates.ts)), not stored in the API, so every
deployment has the same gallery and nothing is created until you save.

![Templates gallery](images/ui/templates.png)

1. **Search** by name or description.
2. **Categories**: All, Extraction, Analysis and Knowledge.
3. **Template card.** Click it to preview. A badge says whether the template **Runs on a default deployment** or
   lists what it **Requires**.
4. **Use Template** opens the template in the builder.
5. **Create from Scratch** opens an empty builder. The navigation bar at the top returns to the other pages.

![Template preview](images/ui/template-preview.png)

1. Number of steps, estimated duration and category.
2. **Requirements**: either *Runs on a default deployment* with where to put the input documents, or the services you
   must add.
3. Key features and typical use cases, useful for customer conversations.
4. **View YAML** shows the template's pipeline definition.
5. **Use This Template** opens it in the builder. *Pipeline Overview* lists each executor.

Templates are ready to run. They use the deployment's own resources through `${ENV_VAR}` references that resolve in
the API and worker containers, so the same template works in every environment:

| What | Template setting | Value |
|---|---|---|
| Input documents (templates that start with **Azure Blob Input Discovery**) | `blob_storage_account`, `blob_container_name`, `prefix` | `${BLOB_STORAGE_ACCOUNT_NAME}`, `content`, `inbox/<template-id>/` |
| Temporary files (**Azure Blob Content Retriever**) | `temp_folder` | `/tmp/contentflow` (writable by the non-root containers) |
| Results (**Azure Blob Output**) | `storage_account_name`, `container_name`, `path_template` | `${BLOB_STORAGE_ACCOUNT_NAME}`, `content`, `output/<template-id>/{year}/{month}/{day}/` |
| AI steps | `endpoint`, `deployment_name` (left empty) or `content_understanding_endpoint` | The deployment's Azure OpenAI model and `${AZURE_CONTENT_UNDERSTANDING_ENDPOINT}` |

| Template | Starts with | Needs beyond a default deployment |
|---|---|---|
| Extract Selected PDFs | Azure Blob Content Retriever (documents chosen in the [Execute dialog](#execute-and-follow-an-execution)) | – |
| PDF Document Extraction | Azure Blob Input Discovery (`inbox/pdf-extraction/`) | – (uses the PDF Extractor, PyMuPDF) |
| Article Summarization, Entity & Knowledge Mapping, Content Understanding & Classification, PII Detection & Redaction, Language Detection & Translation | Azure Blob Input Discovery | – (Content Understanding and Azure OpenAI from the deployment's AI Foundry resource) |
| Multi-Format Document Processing (Python libraries / Content Understanding) | Azure Blob Input Discovery | – |
| Financial Annual Report KPI + Risk Extraction | Azure Blob Input Discovery (`inbox/financial-annual-report-extraction/`) | – (17 steps, many model calls per report) |
| Image & Visual Content Analysis, Multi-Format Document Processing (Document Intelligence) | Azure Blob Input Discovery | An Azure AI Document Intelligence endpoint: replace the `<document-intelligence-resource>` placeholder |
| GPT-RAG Document Ingestion | Azure Blob Input Discovery | An Azure AI Search service and GPT-RAG index: replace the `<enterprise-search-service-name>` and `<gpt-rag-index-name>` placeholders |

Templates that start with **Azure Blob Input Discovery** find their own documents, so they suit vaults and
"process everything in this folder" runs: upload documents to `inbox/<template-id>/` in the `content` container (with
Azure tools, or through a vault's **Upload** button once a vault uses the pipeline) and execute without selecting
documents. To process documents you pick at run time, use **Extract Selected PDFs** or start your pipeline with
**Azure Blob Content Retriever**.

## Build and edit a pipeline

### The builder

![Pipeline builder with a template loaded](images/ui/builder-overview.png)

1. **Title and description.** The template name until you save, then the pipeline's name, revision and approval status.
2. **Toolbar.** **New Pipeline**, **Load Pipeline**, **Save Pipeline**, **Approve** (Approvers only), **Execute** and
   **View Executions**. Buttons the signed-in user can't use are disabled with a tooltip that says why.
3. **Executor palette.** The executor catalog from `GET /api/executors/`, grouped by category with counts.
4. **A node.** It shows the executor's display name, category and description.
5. **Canvas / YAML** toggle.
6. **Canvas controls.** Zoom, fit view and lock.
7. **Notifications** appear at the bottom right (here *Loaded template*).

### Add executors from the palette

![Executor palette with a category expanded](images/ui/executor-palette.png)

1. **Search executors** filters by name or category.
2. **Category.** Click to expand. Each category shows its first two executors.
3. **Executor.** Click it to open its configuration dialog, then **Save Configuration** to place it on the canvas.
   You can also drag it.
4. **Hover card** with the executor's description from the catalog.
5. **View N more / Show less** expands the category.
6. Notifications confirm each change (here *Executor removed*, after a node was deleted).

The category labels map to the catalog categories: Input Sources (`input`), Content Extraction (`extract`),
Transformation (`transform`), AI Analysis (`analyse`), Utility, Output Destinations (`output`), Pipeline Control
(`pipeline`, sub-pipelines), Document Sets (`document_set`) and Control Flow (`control_flow`, `for_each_content`).
For what each executor does and its settings, see the [Executor reference](07-executor-reference.md).

### Configure an executor

Double-click a node, or click a palette item, to open its configuration dialog. The form is generated from the
executor's `settings_schema` in the catalog. Each field's tooltip (ⓘ) shows the catalog description.

![Executor configuration dialog](images/ui/executor-config.png)

1. The executor type being configured.
2. **Name** is the node label and the YAML `name`. **Description** is shown on the node.
3. **Executor Settings.** Checkboxes, selects, numbers, text areas and text inputs, generated from the catalog.
4. Required settings are marked `*`. Use `${ENV_VAR}` or `${keyvault:<secret-name>}` references for
   environment-specific values and secrets. Literal credentials are rejected when you save.
5. Select fields list the allowed values (here the credential type, `default_azure_credential` by default).
6. **Save Configuration** validates required fields and number ranges (references such as `${ENV_VAR}` are accepted
   in any field), then updates the node.

The dialog starts from the catalog defaults but writes only what you set. A setting left empty, or left at its catalog
default, isn't written to the YAML, so the executor's own default applies. Numeric settings without a default (such
as `max_tokens` and `temperature` of the AI executors) start empty. List settings (catalog type `array`) accept
comma- or newline-separated values or a JSON array, and object settings accept JSON. Settings already in the YAML
keep the value written there.

AI executors read their endpoint and model from the deployment when you leave them empty, so the same pipeline runs
in every environment:

![AI executor configuration](images/ui/ai-executor-config.png)

1. **Azure OpenAI Endpoint.** Leave empty to use the deployment's `AZURE_OPENAI_ENDPOINT` (the placeholder text shows
   this).
2. **Model Deployment Name.** Leave empty to use the deployment's default model (`AZURE_OPENAI_DEPLOYMENT_NAME`).
3. **Credential Type.** `default_azure_credential` uses the container's managed identity. No key needed.
4. **Input Field.** The field to read. Here it's `pdf_output.text`, the PDF Extractor's output.

Leave **Temperature** and **Max Tokens** empty unless you need them: the model's defaults then apply.

### Connect, move and delete nodes

![Editing on the canvas](images/ui/canvas-editing.png)

1. **Input handles** at the top and left of each node.
2. **Output handles** at the bottom and right. Drag from an output handle to another node's input handle to connect.
3. **Double-click** a node to configure it. Drag it to move it.
4. **×** (on hover) deletes the node and its connections. Selecting a node and pressing **Delete** does the same.
5. **Connection.** Click it to select it (it turns red), then press **Delete** or **Backspace** to remove it.
6. **Save Pipeline.** A leading `*` means unsaved changes.
7. **Execute** stays disabled until the pipeline is saved (and, by default, approved).

How connections become YAML: one source connected to several targets becomes a `parallel` edge, several sources
into one target become a `join` edge with `wait_strategy: all`, and everything else is `sequential`. Conditional
routing, `wait_strategy: any`, `execution_sequence` and variables are authored in YAML; the canvas shows conditional
connections as dashed, labelled edges and keeps all of these when you edit (see
[Canvas and YAML round-tripping](#tips)). See [Pipeline authoring](06-pipeline-authoring.md#authoring-in-the-web-ui-or-in-yaml).

### Use the YAML view

![YAML editor](images/ui/yaml-editor.png)

1. **Canvas / YAML.** Switching to YAML generates the document from the canvas.
2. **Status banner.** Green when the YAML is valid and in sync, yellow when it's modified but not applied, red with
   the parser message when the YAML is invalid.
3. **Monaco editor** with YAML highlighting, bundled with the web app (no CDN). It loads the first time you open the
   YAML view. Here the pipeline name and description were edited.
4. **Apply Changes** rebuilds the canvas from the YAML. It's disabled while the YAML is invalid.

The YAML view is the quickest way to paste a definition (for example from [Solution scenarios](15-solution-scenarios.md)),
review every setting before saving, or author constructs the canvas doesn't draw. The generated YAML contains the
settings you set, plus `position` for each executor (a UI-only field the engine ignores). Applying YAML doesn't save:
use **Save Pipeline**.

Pipelines created through the API without UI layout (YAML only) open on the canvas too: executors without a
`position` are laid out top to bottom from their connections.

## Save a pipeline (revisions)

**Save Pipeline** (requires `ContentFlow.Author`) opens the save dialog. The first save creates the pipeline. Later
saves update it.

![Save Pipeline dialog](images/ui/save-dialog.png)

1. **Pipeline Name** (required, unique). The API derives the pipeline ID from it, for example
   `docs-demo-pdf-extraction_7aacfbea`. For a template or pasted YAML, the name is pre-filled.
2. **Tags**, comma-separated.
3. **Version label.** Free text (for example `1.2.0`) stored with the pipeline and shown in the **Load Pipeline**
   list. It's for your release notes; the API assigns the revision number.
4. **Timeout (s)** is enforced: an execution that runs longer fails with *Execution timed out after N seconds*
   (1 to 86400, default 600).
5. **Enabled.** A disabled pipeline can't be executed (`409 Pipeline is disabled`), and vaults skip it.

Retries are a deployment setting, not a pipeline setting: the API's execution runner retries an execution that was
interrupted (for example by a scale-in) up to `EXECUTION_MAX_ATTEMPTS` times.

When the save succeeds, the pipeline gets **Revision 1** in **Draft** state, the URL gains `&pipeline=<id>`, and
a *Pipeline saved* notification appears:

![Saved pipeline in Draft state](images/ui/revision-draft.png)

1. **Revision** number.
2. **Draft.** This revision isn't approved yet.
3. **Approve.** Shown only to Approvers (and Admins) while the current revision isn't approved.
4. **Execute** is disabled with the tooltip *An approved revision is required* (when approval is required, the default).
5. **View Executions** is enabled once the pipeline has at least one execution you can see.

Every save that changes the generated YAML creates a **new revision**, and the generated YAML includes node positions.
Moving a node and saving is enough to create a new revision that needs approval again.

## Approve a revision

**Approve** (requires `ContentFlow.Approver`) approves exactly the revision shown. It's disabled while there are
unsaved changes, so an approver can't approve something they haven't saved and reviewed. A notification confirms
*Revision N approved for execution*.

![Approved revision](images/ui/revision-approved.png)

1. **Approved.** The current revision is the approved one.
2. **Execute** is now enabled for Operators.
3. **View Executions.**

After a later save, the header shows the new draft and which revision remains approved:

![New draft after an approved revision](images/ui/revision-new-draft.png)

1. **Revision 2** is the current definition.
2. **Draft (revision 1 approved).** Revision 1 is still the approved snapshot.
3. **Approve** approves revision 2.
4. **Execute** stays enabled, and it **runs revision 1** until revision 2 is approved.

Approval is enforced by the API, not the UI:

- **Separation of duties.** With `PIPELINE_ALLOW_SELF_APPROVAL=false` (the default), the person who saved the revision
  can't approve it. For an Approver who saved the current revision, **Approve** is disabled with the tooltip
  *Separation of duties: you authored revision N, so another approver must approve it* (the UI compares the
  revision's author, `updated_by`, with the signed-in user's object ID from `GET /api/auth/me`). The API enforces the
  same rule and returns `403` if called directly.
- **Approval optional.** With `PIPELINE_APPROVAL_REQUIRED=false`, **Execute** is enabled for any saved pipeline and runs
  the current definition.

Vaults follow the same rule: with approval required, the worker runs the approved revision and skips pipelines that
have none. The governance model is described in [Security](04-security.md#pipeline-governance) and
[Worker and vaults](10-worker-and-vaults.md#two-ways-to-run-a-pipeline).

## Execute and follow an execution

**Execute** (requires `ContentFlow.Operator`) opens the **Execute** dialog. It runs the revision that executions use:
the **approved** revision when approval is required (the default), otherwise the saved definition. Your unsaved canvas
is never executed; the dialog warns you when you have unsaved changes.

![Execute dialog with a browsed and an uploaded document and a parameter](images/ui/execute-dialog.png)

1. **Documents** (optional) become `inputs.content`:
   - **Browse** lists documents in the deployment's execution content container (`GET /api/content/?prefix=`, up to
     200 at a time; execution result artifacts under `executions/` aren't listed). Type a path prefix, click
     **List** and select documents with the checkboxes.
   - **Upload** stores files for this execution (`POST /api/content/uploads`) under
     `uploads/<your-object-id>/<random-id>/<file-name>` and selects them. The dialog checks the deployment's limits
     first (by default 20 files per upload and 100 MiB per file, from `GET /api/auth/me`). Uploads are all-or-nothing:
     if one file is rejected, none is stored.
2. **Selected** lists the documents that will be sent, here one browsed and one uploaded PDF. An execution accepts at
   most `EXECUTION_MAX_CONTENT_ITEMS` documents.
3. **Parameters** become `inputs.parameters`. The dialog shows one required field per `${inputs.<name>}` placeholder
   in the revision that runs (the pipeline's `declared_parameters`). Choose **Text**, **Number** or **Boolean** for
   each value; a placeholder that is a whole setting value receives the typed value. Here the demo pipeline (the
   *Extract Selected PDFs* template) writes its results to `docs-demo/output/${inputs.batch_label}/`.
4. **Execute** sends the request with a new `Idempotency-Key`. If the response is lost (network error or `5xx`) and
   you click **Execute** again with the same inputs, the same key is reused, so the API returns the original
   execution instead of starting a second one. Validation errors from the API (for example
   *inputs.content[0].id.container is not allowed* or *Missing required parameters*) are shown in the dialog.

Documents are processed only by pipelines that start with a step that reads the given content, such as **Azure Blob
Content Retriever**. When the pipeline starts with **Azure Blob Input Discovery** (or the web scraper), the dialog
says so: that step lists its own storage location and ignores selected documents, so execute it without documents.

The API accepts the execution (`202`), stores it in Cosmos DB as `pending`, and a durable runner in one of the API
replicas claims and runs it. The execution dialog opens immediately. It streams events (server-sent events over an
authenticated `fetch`) and re-reads the execution record every 5 seconds until the run ends:

![Execution in progress](images/ui/execution-running.png)

1. **Overall status badge.** **PENDING** until a runner picks the execution up, then **RUNNING** as soon as the first
   execution or executor event arrives, then the final status.
2. **Executor status.** Executors appear as they're invoked: *running*, then *completed* or *failed*.
3. **Events** tab with a live count.
4. **Cancel execution** (Operators for their own executions, Admins for any) requests cancellation
   (`POST /api/pipelines/executions/{id}/cancel`); the badge shows *Cancelling…* until the runner stops.

When the stream ends, the dialog reloads the final record:

![Completed execution](images/ui/execution-completed.png)

1. Pipeline name and final status: **COMPLETED**, **FAILED** or **CANCELLED**.
2. Execution ID, revision, start time and duration. Quote the execution ID when you look up logs or the result.
3. **Executor Status** tab, one row per executor ID.
4. **Events** tab.
5. **Result** tab with the outputs and the result artifact (see [Result](#result)).
6. Click an executor to see its output.

| Execution status | Meaning |
|---|---|
| `pending` | Accepted and queued in Cosmos DB, waiting for a runner, or released during a scale-in |
| `running` | A runner holds the lease and is executing |
| `completed` | All executors finished. The result artifact has been written. |
| `failed` | An executor failed (with `fail_pipeline_on_error`), the run timed out, or it was abandoned after the maximum attempts |
| `cancelled` | Cancelled from the execution dialog or through the API |

Executor rows can also show `skipped` (for example when a condition isn't met). For the durability model behind these
states, see [Execution lifecycle and durability](09-api-reference.md#execution-lifecycle-and-durability).

## Review results, history, outputs and events

### Result

![Result tab with the outputs and the loaded result artifact](images/ui/execution-result.png)

1. **Outputs** from the execution record: the number of content items (`outputs.content_count`) and, when the result
   is small enough to keep in the record, the items themselves (**View outputs**). Larger results are marked as kept
   only in the result artifact.
2. **Result artifact**: the location, size and SHA-256 of `executions/<execution-id>/result.json`.
3. **Load result** (**Reload** once loaded) reads it through the API (`GET /api/pipelines/executions/{id}/result`,
   with the same visibility rules as the execution: Readers see all, Operators their own). Opening the tab loads it.
4. **Download** saves the complete file as `<execution-id>-result.json`.
5. The result JSON (the first 200 KB on screen): `execution_id`, `pipeline_id`, `pipeline_revision` and one entry per
   output content item in `content`.

The result holds every output content item with all the fields executors added. For example, the AI pipeline built for
this guide (PDF Extractor → Text Summarizer → Entity Extraction, using the deployment's default model) produced
`data.summary` (a paragraph summary of the sample PDF) and `data.entities` (`person`, `location`, `event` and other
lists). See [Result artifact](09-api-reference.md#result-artifact).

### Executor output

![Executor output](images/ui/executor-output.png)

1. Executor ID, status and timestamp.
2. **Output Data.** The content items as the executor emitted them: `id` (source, container, path), `data` (the
   fields executors added) and `executor_logs`.

Executor outputs and event payloads larger than `EXECUTION_EVENT_MAX_BYTES` are stored in the execution record as
`{"truncated": true, "size_bytes": …, "note": "Full output is available in the execution result artifact."}`. That's
typical for extraction and AI executors. The executor list marks such outputs, and the output dialog offers
**Open Result** to jump to the complete result.

### Events

![Execution events](images/ui/execution-events.png)

1. **Events** tab.
2. Each event shows its type, executor, time and, where present, **View data** (the event payload) or error details
   with the error type, message and stack trace.

Typical event types are `execution_started`, `superstep_started` and `superstep_completed`, `executor_invoked`,
`output`, `executor_completed` and `executor_failed`, and `status`. The record keeps at most `EXECUTION_MAX_EVENTS`
(300) events.

### Execution history

**View Executions** lists the last ten executions of the pipeline that you're allowed to see:

![Execution history](images/ui/execution-history.png)

1. Pipeline name.
2. One row per execution, with start, completion, duration and the start of any error. Click it to open the
   execution dialog.
3. Status.
4. **Refresh.**

Readers and Admins see every execution. Operators see **only executions they started**. An Author or Approver without
Reader or Operator can't list executions, so the button stays disabled.

## Load or delete a pipeline

![Saved Pipelines dialog](images/ui/load-pipeline.png)

1. **Search** by name or description.
2. **Pipeline card** with the last update, revision, version label, approval state (*Approved*, *Revision N
   approved* or *Not approved*) and *Disabled* when the pipeline is disabled. Click it to load it. The canvas is
   always built from the pipeline's YAML, so pipelines saved through the API render too.
3. **Delete** (trash icon, shown only to `ContentFlow.Admin`) asks for confirmation. The API returns `409` while a vault
   references the pipeline. Deleting a pipeline doesn't delete its execution records or result artifacts. Those follow
   the retention policy (`EXECUTION_RETENTION_DAYS`).

**New Pipeline** clears the canvas (and asks first if there are unsaved changes).

## Vaults: continuous processing

A vault binds a pipeline to the **worker**, which crawls the pipeline's first input executor on a schedule and
processes whatever it finds, with no user clicking **Execute**. Use vaults for "drop documents here and they get
processed" scenarios. Vaults are deployed with `DEPLOYMENT_PROFILE=full` (the default). For the architecture,
scheduling and failure handling, see [Worker and vaults](10-worker-and-vaults.md).

> [!IMPORTANT]
> Vaults honour pipeline governance. With `PIPELINE_APPROVAL_REQUIRED=true` (the default) the worker runs the
> **approved** revision, so saving a change to a vault's pipeline doesn't change processing until the new revision is
> approved. A pipeline without an approved revision, a disabled pipeline, or one that needs `${inputs.*}` parameters
> is skipped, and the vault shows a **Skipped** record that says why.

### 1. Prepare the pipeline

Use a pipeline that starts with an input executor and writes its results somewhere durable (for example
**Azure Blob Output**). The vault pipeline for this guide was pasted into the YAML view, applied, saved and approved:

```yaml
pipeline:
  name: docs-demo-vault-pdf
  description: 'Continuously discover PDFs under docs-demo/vault-inbox/, extract and chunk the text, and save the results to Blob Storage.'
  executors:
    - id: discover
      name: Discover vault inbox
      type: azure_blob_input_discovery
      position: { x: 250, y: 50 }
      settings:
        blob_storage_account: ${BLOB_STORAGE_ACCOUNT_NAME}
        blob_container_name: content
        prefix: docs-demo/vault-inbox/
        file_extensions: .pdf
        batch_size: 10
        polling_interval_seconds: 60
    - id: retrieve
      name: Retrieve content
      type: azure_blob_content_retriever
      position: { x: 250, y: 200 }
      settings:
        temp_folder: /tmp/contentflow
    - id: extract
      name: Extract PDF text
      type: pdf_extractor
      position: { x: 250, y: 350 }
    - id: chunk
      name: Chunk text
      type: recursive_text_chunker
      position: { x: 250, y: 500 }
      settings:
        input_field: pdf_output.text
    - id: save
      name: Save results
      type: azure_blob_output
      position: { x: 250, y: 650 }
      settings:
        storage_account_name: ${BLOB_STORAGE_ACCOUNT_NAME}
        container_name: content
        path_template: docs-demo/output/vault/
  edges:
    - { from: discover, to: retrieve, type: sequential }
    - { from: retrieve, to: extract, type: sequential }
    - { from: extract, to: chunk, type: sequential }
    - { from: chunk, to: save, type: sequential }
```

### 2. Add content to the source location

Put documents where the input executor looks **before or after** creating the vault. The first crawl picks up
everything that matches, and later crawls pick up blobs modified since the last checkpoint.

Once the vault exists, the simplest way is **Upload** on the vault card (or **Upload Content** in the vault's
executions view). It requires `ContentFlow.Author` or `ContentFlow.Operator`:

![Upload Content dialog with one uploaded and one conflicting file](images/ui/vault-upload.png)

1. Drop files or **Browse Files**. Files larger than the deployment's upload limit (100 MiB by default) are marked
   before anything is sent.
2. **Upload N File(s)** sends one request per file (`POST /api/vaults/{vault_id}/content`) and shows progress. The API
   stores each file in the container and under the `prefix` of the pipeline's first **Azure Blob Input Discovery**
   step (the approved revision when approval is required), so the next crawl picks it up.
3. Each file shows where it was stored (`<container>/<path>`) or why it failed. Existing files are never overwritten:
   a file with the same name fails with *A file with this name already exists*. When the API rate-limits the uploads
   (`429`), the dialog waits for the `Retry-After` time and tries the file again.

The upload is rejected when the vault's pipeline has no approved revision, has no Azure Blob Input Discovery step, or
reads from a storage account other than this deployment's (`${BLOB_STORAGE_ACCOUNT_NAME}`).

For bulk loads or automated feeds, write to the same location with the Azure CLI, Storage Explorer, Azure Data
Factory or the upstream system. That identity needs **Storage Blob Data Contributor** on the account, and in private
mode network access to it:

```bash
az storage blob upload --auth-mode login --account-name <storage-account> \
  --container-name content --name docs-demo/vault-inbox/sample.pdf --file sample.pdf
```

### 3. Create the vault

![Content Vaults page](images/ui/vaults-list.png)

1. **Create Vault** (disabled without `ContentFlow.Author`).
2. **Search** by name, description or tag.
3. The **pipeline** the vault is bound to.
4. **Edit** (on hover, `ContentFlow.Author`) changes the name, description, enabled state, output saving and tags.
   The bound pipeline can't be changed.
5. **Delete** (on hover, `ContentFlow.Admin`). It deletes the vault, its execution records and its crawl
   checkpoints. Source documents and outputs in storage remain.
6. **View Executions** and **Upload** (`ContentFlow.Author` or `ContentFlow.Operator`).

Actions the signed-in user can't perform aren't shown.

![Create New Vault dialog](images/ui/vault-create.png)

1. **Vault Name** (required).
2. **Content Pipeline** (required). The list shows every pipeline, so pick one that starts with an input executor.
3. **Enabled.** Only enabled vaults are crawled.
4. **Save Execution Output.** Stores the full processed content on each vault execution record in Cosmos DB, instead
   of identifiers only. It's useful for demos, but consider record size and data residency for production.
5. **Tags.** Type a tag and click **Add**.
6. **Create Vault** (requires `ContentFlow.Author`).

Within seconds (the worker refreshes its schedule every `SCHEDULER_SLEEP_INTERVAL_SECONDS`, 5 s by default), a source
worker sees the new vault and crawls it immediately. Later crawls follow the input executor's
`polling_interval_seconds`. When the setting is absent (the builder doesn't write it unless you set it), the worker
uses `DEFAULT_POLLING_INTERVAL_SECONDS` (60 in deployed environments).

### 4. Monitor crawls and processing

![Vault executions](images/ui/vault-executions.png)

1. Vault name, description, bound pipeline and tags.
2. **Latest Crawl Checkpoint.** The input executor, the source worker that crawled, and the crawl start time.
   The next crawl picks up only content modified after it.
3. **Time range.** The default is the **last 24 hours**. Choose *All* or a longer range to see older runs.
4. **Auto-Refresh** reloads every 5 seconds. If the API rate-limits the refresh (`429`), it pauses for the
   `Retry-After` time instead of retrying.
5. A vault execution, expanded: one record per discovered **batch**, with status, number of items, timestamps and
   duration. Expanding a row shows the status message, error and worker IDs.
6. **View details** (eye icon).

A **Skipped** record (neutral badge, with its reason under the badge) means the worker didn't run the pipeline, for
example *Skipped: Pipeline '<name>' has no approved revision…*, *…is disabled…* or *…declares input parameters…*. The worker keeps one record per vault and reason and
counts repeats (*Seen N times, last checked …* in the expanded row) instead of writing a new record at every check.
Approve the revision or enable the pipeline, and the next crawl runs it. Failed crawls show a **Failed** record with
the error.

![Vault execution details](images/ui/vault-execution-details.png)

1. Execution metadata: execution and task IDs, status, timestamps, duration and number of items.
2. **Source Worker ID.** The process that discovered the batch.
3. **Processing Worker ID.** The process that ran the pipeline on it.
4. **Content.** The processed items (canonical IDs listed, expandable JSON, copy button). With **Save Execution
   Output** off, this holds identifiers only.

In this run, the PDF already under `docs-demo/vault-inbox/` was discovered and processed within seconds of creating
the vault, and the PDF uploaded with **Upload** was picked up by the next crawl a minute later
(`polling_interval_seconds: 60`). The outputs were written under `docs-demo/output/vault/`.

## Knowledge graph (preview)

**Knowledge Graph** in the navigation bar (`/?view=graph`, marked *Preview*) opens an interactive knowledge-graph
explorer. A banner at the top says what it is: a **preview with sample data**. It shows static sample graphs bundled
with the web app ([`src/data/knowledgeGraphData.ts`](../contentflow-web/src/data/knowledgeGraphData.ts)) and doesn't
read from the API, your vaults or the knowledge graph executors. Adding, editing or deleting nodes and relationships
changes only the in-browser view, and the download button exports the graph as JSON. It's kept (rather than removed)
because it helps explain the knowledge-graph scenario in demos; the clear labelling avoids mistaking it for live
data.

![Knowledge graph preview with sample data](images/ui/knowledge-graph.png)

To build real knowledge graphs from documents, use the knowledge graph executors (see
[AI analysis executors](executors/ai-analysis.md) and the knowledge graph scenario in
[Solution scenarios](15-solution-scenarios.md)).

## What each role can do

The UI reads the caller's roles and the deployment's governance switches from `GET /api/auth/me` and shows only the
actions the user can perform: unavailable buttons are disabled with a tooltip that names the missing role, and
destructive actions (delete) are hidden. `ContentFlow.Admin` satisfies every check. The API enforces every rule
regardless of what the UI shows.

| UI action | Reader | Operator | Author | Approver | Admin | UI behaviour without the role |
|---|:-:|:-:|:-:|:-:|:-:|---|
| See pipelines, vaults, executor palette | ✅ | ✅ | ✅ | ✅ | ✅ | Lists fail to load (no role at all) |
| Browse templates, edit on the canvas or in YAML (unsaved) | ✅ | ✅ | ✅ | ✅ | ✅ | Always available (local only) |
| **Save Pipeline** | | | ✅ | | ✅ | Button disabled, tooltip *Requires the ContentFlow.Author role* |
| **Approve** | | | | ✅ ¹ | ✅ ¹ | Button hidden; disabled with a separation-of-duties tooltip for the revision's author ¹ |
| **Execute** (Execute dialog, upload documents for an execution) | | ✅ | | | ✅ | Button disabled, tooltip *Requires the ContentFlow.Operator role* |
| Browse documents in the Execute dialog | ✅ | ✅ | | | ✅ | – |
| **View Executions**, execution details and **Result** | ✅ all | ✅ own | | | ✅ all | Button disabled when no visible executions |
| **Cancel execution** | | ✅ own | | | ✅ all | Button hidden |
| Delete a pipeline (Load dialog) | | | | | ✅ | Trash icon hidden |
| **Create Vault** | | | ✅ | | ✅ | Button disabled, tooltip *Requires the ContentFlow.Author role* |
| Edit a vault | | | ✅ | | ✅ | Edit icon hidden |
| **Upload** documents to a vault | | ✅ | ✅ | | ✅ | Upload buttons hidden |
| Delete a vault | | | | | ✅ | Trash icon hidden |
| Vault executions and checkpoints | ✅ | ✅ | ✅ | ✅ | ✅ | – |
| **System Health** details | ✅ | | | | ✅ | Services shown as *Offline* |

¹ Not for a revision they saved themselves, unless `PIPELINE_ALLOW_SELF_APPROVAL=true`.

Deployment switches also affect the UI. With `FEATURE_PIPELINE_AUTHORING_ENABLED=false`, **Save** is disabled and
**Approve** and pipeline delete are hidden for everyone. With `FEATURE_VAULTS_ENABLED=false`, the **Vaults** tab is
hidden and `/?view=vaults` says vaults aren't enabled. With `PIPELINE_APPROVAL_REQUIRED=false`, **Execute** is
enabled for any saved pipeline and the Execute dialog says it runs the saved definition.

Here's the builder for a user who holds only `ContentFlow.Reader`:

![Builder as seen by a Reader](images/ui/role-reader.png)

1. **Save Pipeline** is disabled.
2. **Execute** is disabled and **Approve** isn't shown.
3. **View Executions** works, because Readers can see all executions.

Typical personas: business users who run approved pipelines get **Operator** (plus **Reader** if they need
everyone's executions). Solution builders get **Author** and **Operator**. Reviewers get **Approver** and **Reader**.
Platform owners get **Admin**. The full endpoint matrix is in the [API reference](09-api-reference.md#role-matrix)
and the role design in [Security](04-security.md#roles-and-permissions).

## Notifications and errors

Notifications (toasts) appear at the bottom right. Success messages close by themselves. Errors repeat the API's
message, which usually says exactly what to fix:

![Error notification for a literal credential](images/ui/error-toast.png)

1. The API rejected the save because `credential_key` held a literal value: *Credential settings must reference a
   secret instead of holding a literal value. Use ${keyvault:&lt;secret-name&gt;} (recommended) or ${ENV_VAR}.
   Offending settings: …*. Nothing was saved.

| Message | Cause | What to do |
|---|---|---|
| *Failed to load executors and pipelines* / *Failed to load pipelines* | API unreachable, CORS, or the user has no ContentFlow role | Check the API URL in `/config.js`, CORS (`API_ADDITIONAL_CORS_ORIGINS`), and role assignment |
| *Cannot save an empty pipeline* | No nodes on the canvas | Add executors first |
| *Failed to save pipeline. A pipeline with the name '…' already exists.* | Name taken | Choose another name, or load and update the existing pipeline |
| *Failed to save pipeline. Credential settings must reference a secret…* | Literal key, password or secret in a setting | Store the secret in Key Vault and reference `${keyvault:<name>}` |
| *Failed to save pipeline. Invalid pipeline definition* / validation detail | YAML the API can't accept | Fix in the YAML view. See [Pipeline authoring](06-pipeline-authoring.md). |
| *Failed to approve pipeline. Separation of duties…* | You saved this revision | Ask another Approver |
| *Failed to approve pipeline. Revision N is not the current revision…* | Someone saved a newer revision | Reload the pipeline, review, approve again |
| *Pipeline has no approved revision* / *Pipeline is disabled* (in the Execute dialog) | Governance checks | Approve a revision, or enable the pipeline in the save dialog |
| *Missing required parameters…* / *Parameters not declared by the pipeline…* (in the Execute dialog) | The parameters don't match the revision that runs | Fill every parameter the dialog lists; if the approved revision differs from your draft, approve the draft first |
| *inputs.content[N]…* (in the Execute dialog) | A selected document isn't allowed (container outside `EXECUTION_ALLOWED_CONTAINERS`, invalid path, too many documents) | Choose documents from the **Browse** list or upload them |
| *Upload at most N files at a time* / *Larger than the … upload limit* | The upload breaks `UPLOAD_MAX_FILES` or `UPLOAD_MAX_FILE_BYTES` | Upload fewer or smaller files, or ask the platform team to raise the limits |
| *A file with this name already exists* (vault upload) | Vault uploads never overwrite | Rename the file, or replace it with Azure tools |
| *Too many requests. Try again in N s.* | The API's per-user rate limit (`RATE_LIMIT_PER_MINUTE`, or `RATE_LIMIT_EXECUTE_PER_MINUTE` for executions) answered `429` | Wait the indicated time; background refreshes pause automatically |
| *Failed to delete pipeline. Pipeline is in use by vaults…* | A vault references the pipeline | Delete the vault first (Admin) |
| *Insufficient permissions* (any action) | Missing role | See [What each role can do](#what-each-role-can-do) |
| *Failed to load vault executions…* | API or vault feature unavailable | Check `FEATURE_VAULTS_ENABLED` and the API |
| *Pipeline '…' has YAML the canvas cannot show* | The stored YAML isn't a valid pipeline document | Fix it through the [API](09-api-reference.md#create-or-update-a-pipeline) |

Failed executions show the error in the execution dialog (the first 500 characters at the top, and the error type,
message and stack trace in the failing executor's output and in the Events tab) and in the first 100 characters of
the history row. For deeper diagnosis,
use the execution ID with the queries in [Operations](11-operations.md) and see
[Troubleshooting](14-troubleshooting.md#web-ui).

## Tips

**Canvas and YAML round-tripping.** The YAML is the source of truth; the canvas draws its executors and connections.
**Apply Changes** and **Save Pipeline** keep everything the canvas doesn't model: `execution_sequence` (minus deleted
executors), `variables`, other pipeline and top-level keys, other pipelines in a `pipelines:` list, executor keys
other than `id`, `name`, `type`, `position`, `description` and `settings`, and advanced edges (conditional `to:`
targets, edge `condition`, `wait_strategy: any`, extra edge keys). While you don't change connections, the edges are
written back exactly as they were. When you add or remove connections, advanced edges keep their remaining
connections, and the other connections are regrouped into `sequential`, `parallel` and `join` edges. Conditions
themselves are edited in YAML. See [Pipeline authoring](06-pipeline-authoring.md).

**Review the YAML before saving.** The dialogs write only the settings you set, so the YAML view shows exactly what
will run. It's the quickest check for wrong input fields or literal values before the API rejects them.

**Use environment references.** `${BLOB_STORAGE_ACCOUNT_NAME}`, `${AZURE_OPENAI_ENDPOINT}` and other `${ENV_VAR}`
references resolve in the API and worker containers. Secrets belong in Key Vault as `${keyvault:<name>}`. That keeps
one pipeline definition portable across dev, test and production.

**Know which revision runs.** With approval required, API executions and vaults both run the approved snapshot
(`approved_revision`). The header badges (*Revision N*, *Draft (revision M approved)*) and the Execute dialog
(*Runs revision M*) tell you which one.

**Approval checklist.** Before approving, open the YAML view and check the input location (container and prefix), the
output destinations, AI model and endpoint settings, and that secrets are references. Approval is the control point
that makes a definition executable by Operators and by vaults.

**Demo flow.** Templates → *Extract Selected PDFs* → Save → Approve (as a second user, or with self-approval enabled
for the demo environment) → Execute → **Upload** a PDF in the Execute dialog → Execute → watch the executors run →
open the **Result** tab and download `result.json`. For "drop documents and they get processed", use *PDF Document
Extraction* in a vault and upload through the vault's **Upload** button. Each loop takes a few minutes. For a
scripted 30-minute storyline, see [Solution overview](01-solution-overview.md#running-a-demo).

## Known issues and limitations

Plan around these in demos and pilots.

| Area | Behaviour | Workaround |
|---|---|---|
| Documents and discovery steps | Pipelines that start with **Azure Blob Input Discovery** (or the web scraper) list their own source and ignore documents selected in the Execute dialog. The dialog points this out. | Execute such pipelines without documents, or start the pipeline with **Azure Blob Content Retriever** |
| Conditional routing on the canvas | Conditions, `wait_strategy: any` and `execution_sequence` are shown and kept, but edited only in YAML. New connections drawn on the canvas are plain `sequential`, `parallel` or `join` edges. | Edit conditions in the YAML view |
| Multi-pipeline documents | A YAML document with a `pipelines:` list (sub-pipelines) opens on the canvas with its main pipeline; the other pipelines are kept unchanged in the YAML but aren't drawn | Edit sub-pipelines in the YAML view ([Pipeline authoring](06-pipeline-authoring.md)) |
| Node positions | Positions are stored in the YAML, so moving a node and saving creates a new revision that needs approval again | Arrange the canvas before asking for approval |
| YAML editor size | The Monaco editor (about 1 MB compressed) loads the first time you open the YAML view in a session | – |
| Knowledge graph | Preview with built-in sample data; not connected to pipelines or storage, and edits aren't persisted | Use the knowledge graph executors and the **Result** tab for real data |
| Sessions | Tokens live in `sessionStorage`. A new tab or browser restart signs in again (usually silently with SSO). | – |

## Run the UI locally

To run the web app against a local API (development mode, no sign-in) or against a deployed API with Entra sign-in,
follow [Local development: run the web app](13-local-development.md#run-the-web-app). In short:

```bash
cd contentflow-web
npm ci
VITE_API_BASE_URL=http://localhost:8090/api/ VITE_AUTH_ENABLED=false npm run dev   # http://localhost:8080
npx tsc -b --noEmit && npm run lint && npm run build                                # checks to run before a PR
```

`VITE_AUTH_ENABLED=false` works only with an API running with `ENVIRONMENT=development` and `AUTH_ENABLED=false`. That
API treats every request as a local Admin, so use it only on your workstation. A local API that shares a deployed
environment's Cosmos DB also shares its execution queue: set `EXECUTION_RUNNER_ENABLED=false` if you want the
deployed replicas, not your workstation, to run the executions you start.

## Related documents

- [Solution overview](01-solution-overview.md): positioning and the demo storyline
- [Deployment guide](03-deployment-guide.md): Container Apps authentication, Entra setup, verifying the deployment
- [Security](04-security.md): roles, approval and separation of duties, secrets
- [Pipeline authoring](06-pipeline-authoring.md): the YAML model behind the builder
- [Executor reference](07-executor-reference.md) and its category pages, such as [input](executors/input.md),
  [extraction](executors/extraction.md), [AI analysis](executors/ai-analysis.md) and [output](executors/output.md)
- [API reference](09-api-reference.md): endpoints, execution contract, result artifact
- [Worker and vaults](10-worker-and-vaults.md): how vaults are crawled and processed
- [Configuration reference](12-configuration-reference.md#web-runtime-configuration): web runtime configuration
- [Local development](13-local-development.md): running the web app, API and worker locally
- [Troubleshooting](14-troubleshooting.md#web-ui): web UI problems
