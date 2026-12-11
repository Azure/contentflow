# Web UI guide

This guide shows how to use the ContentFlow web app. It covers signing in, building a pipeline from a template or
from scratch, configuring executors, the YAML view, saving revisions, approving and executing pipelines, following
executions, and running vaults. It also explains what each role sees, the error messages you'll meet, and the
current limitations to plan around when you demo or roll out ContentFlow.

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
- [Review execution history, outputs and events](#review-execution-history-outputs-and-events)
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
| Pipeline builder | `/?view=pipeline[&pipeline=<id>]` | Build on a canvas or in YAML, save, approve, execute, view executions | pipelines, executors, executions |
| Templates | `/templates` | Browse built-in templates and open one in the builder | none (templates ship in the web bundle) |
| Vaults | `/?view=vaults[&vaultId=<id>]` | Create vaults, monitor crawls and processing | vaults, vault executions, crawl checkpoints |
| Knowledge graph | `/?view=graph` | Preview only, sample data (not in the navigation bar) | none |

The routes are deep-linkable. For example, `/?view=pipeline&pipeline=<pipeline-id>` opens a saved pipeline in the
builder, which is handy for demo scripts and runbooks.

## Runtime configuration and sign-in

### Runtime configuration (`/config.js`)

One web image serves every environment. When the container starts,
[`docker/15-contentflow-config.envsh`](../contentflow-web/docker/15-contentflow-config.envsh) writes `/config.js`
(`window.__CONTENTFLOW_CONFIG__`) from the container's environment variables, and renders the nginx
Content-Security-Policy with the API origin and the Entra authority. `/config.js` is never cached.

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
`GET /api/auth/me`, which also returns the deployment's governance flags. The UI uses them to enable or disable
actions (see [What each role can do](#what-each-role-can-do)). With sign-in disabled for local development,
the user menu isn't shown.

> [!NOTE]
> A user who signs in successfully but has **no ContentFlow app role** can open the app, but every list fails with
> `403`, so the home page shows *Failed to load pipelines*. Assign at least `ContentFlow.Reader`. See
> [Give users and workloads access](03-deployment-guide.md#give-users-and-workloads-access).

## Navigation and the home page

![Home page with the workspace tables](images/ui/home.png)

1. **Navigation bar.** **Home**, **Pipeline Builder**, **Vaults** and **Templates**. The user menu appears at the
   right end when sign-in is enabled.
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
3. **Template card.** Click it to preview.
4. **Use Template** opens the template in the builder.
5. **Create from Scratch** opens an empty builder.

The Templates page has no navigation bar. Use **Create from Scratch** or the browser's back button to return.

![Template preview](images/ui/template-preview.png)

1. Number of steps, estimated duration and category.
2. Key features.
3. Typical use cases, useful for customer conversations.
4. **View YAML** shows the template's pipeline definition.
5. **Use This Template** opens it in the builder. Below the use cases, *Pipeline Overview* lists each executor.

Templates are starting points, not ready-to-run pipelines. Most leave environment-specific settings empty, and some
need services your deployment may not have (for example Azure AI Search or a Document Intelligence endpoint). For
this guide the **PDF Document Extraction** template was adapted as follows to run in a default basic-mode
deployment:

| Executor | Template value | Changed to | Why |
|---|---|---|---|
| Azure Blob Input Discovery | `blob_storage_account` empty | `${BLOB_STORAGE_ACCOUNT_NAME}` and `prefix: docs-demo/uploads/` | The account is required. The `${ENV_VAR}` reference resolves in the API and worker containers. |
| Azure Blob Content Retriever | `temp_folder` default `./tmp/contentflow` | `/tmp/contentflow` | A writable path. The containers run as a non-root user. |
| Document Intelligence | `doc_intelligence_endpoint` placeholder | Replaced with **PDF Extractor** | The deployment doesn't configure a Document Intelligence endpoint. The PDF Extractor (PyMuPDF) needs no service. |
| Smart Chunking | `input_field: doc_intell_output.text` | `pdf_output.text` | Reads the PDF Extractor's output field |
| Save Results | no settings | `storage_account_name: ${BLOB_STORAGE_ACCOUNT_NAME}`, `container_name: content`, `path_template: docs-demo/output/pdf/` | The account and container are required |

## Build and edit a pipeline

### The builder

![Pipeline builder with a template loaded](images/ui/builder-overview.png)

1. **Title and description.** The template name until you save, then the pipeline's name, revision and approval status.
2. **Toolbar.** **New Pipeline**, **Load Pipeline**, **Save Pipeline**, **Approve** (Approvers only), **Execute** and
   **View Executions**.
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
6. Notifications confirm each change (here *Executor removed*, after the Document Intelligence node was deleted).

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
6. **Save Configuration** validates required fields and number ranges, then updates the node.

AI executors read their endpoint and model from the deployment when you leave them empty, so the same pipeline runs
in every environment:

![AI executor configuration](images/ui/ai-executor-config.png)

1. **Azure OpenAI Endpoint.** Leave empty to use the deployment's `AZURE_OPENAI_ENDPOINT` (the placeholder text shows
   this).
2. **Model Deployment Name.** Leave empty to use the deployment's default model (`AZURE_OPENAI_DEPLOYMENT_NAME`).
3. **Credential Type.** `default_azure_credential` uses the container's managed identity. No key needed.
4. **Input Field.** The field to read. Here it's `pdf_output.text`, the PDF Extractor's output.

> [!WARNING]
> The dialog pre-fills numeric settings that have no default with their minimum value. For the AI executors that
> means `temperature: 0` and `max_tokens: 16`, and a 16-token limit truncates or empties the model's answer. After
> adding AI executors, open the **YAML** view and delete the `temperature` and `max_tokens` lines unless you want them,
> then **Apply Changes**. See [Known issues](#known-issues-and-limitations).

### Connect, move and delete nodes

![Editing on the canvas](images/ui/canvas-editing.png)

1. **Input handles** at the top and left of each node.
2. **Output handles** at the bottom and right. Drag from an output handle to another node's input handle to connect.
3. **Double-click** a node to configure it. Drag it to move it.
4. **×** (on hover) deletes the node and its connections.
5. **Connection.** Click it to select it (it turns red), then press **Delete** or **Backspace** to remove it.
6. **Save Pipeline.** A leading `*` means unsaved changes.
7. **Execute** stays disabled until the pipeline is saved (and, by default, approved).

How connections become YAML: one source connected to several targets becomes a `parallel` edge, several sources
into one target become a `join` edge with `wait_strategy: all`, and everything else is `sequential`. Conditional
routing, `execution_sequence` and other advanced constructs are YAML-only. See
[Pipeline authoring](06-pipeline-authoring.md#authoring-in-the-web-ui-or-in-yaml) and the [Tips](#tips).

### Use the YAML view

![YAML editor](images/ui/yaml-editor.png)

1. **Canvas / YAML.** Switching to YAML generates the document from the canvas.
2. **Status banner.** Green when the YAML is valid and in sync, yellow when it's modified but not applied, red with
   the parser message when the YAML is invalid.
3. **Monaco editor** with YAML highlighting. Here the pipeline name and description were edited.
4. **Apply Changes** rebuilds the canvas from the YAML. It's disabled while the YAML is invalid.

The YAML view is the quickest way to paste a definition (for example from [Solution scenarios](15-solution-scenarios.md)),
review every setting before saving, or clean up values the dialogs filled in. The generated YAML lists every
setting of every executor (empty values as `''`), plus UI-only fields such as `position`. Applying YAML doesn't save:
use **Save Pipeline**.

## Save a pipeline (revisions)

**Save Pipeline** (requires `ContentFlow.Author`) opens the save dialog. The first save creates the pipeline. Later
saves update it.

![Save Pipeline dialog](images/ui/save-dialog.png)

1. **Pipeline Name** (required, unique). The API derives the pipeline ID from it, for example
   `docs-demo-pdf-extraction_7aacfbea`.
2. **Tags**, comma-separated.
3. **Enabled.** A disabled pipeline can't be executed (`409 Pipeline is disabled`).
4. **Retries** and **Retry Delay (s)** are stored with the pipeline. The API's execution runner doesn't use them. Its
   attempts are governed by `EXECUTION_MAX_ATTEMPTS`.
5. **Timeout (s)** is enforced: an execution that runs longer fails with *Execution timed out after N seconds*.

The **Version** field is shown but not stored by the current API (the pipeline keeps version `1.0`).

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
  can't approve it. The API returns `403` and the UI shows *Failed to approve pipeline. Separation of duties: the
  author of a revision cannot approve it*. The button is still shown to authors who hold the Approver role.
- **Approval optional.** With `PIPELINE_APPROVAL_REQUIRED=false`, **Execute** is enabled for any saved pipeline and runs
  the current definition.

The governance model and its gaps (for example, vaults run the current definition) are described in
[Security](04-security.md#pipeline-governance) and [Worker and vaults](10-worker-and-vaults.md#two-ways-to-run-a-pipeline).

## Execute and follow an execution

**Execute** (requires `ContentFlow.Operator`) calls `POST /api/pipelines/{id}/execute` with **empty inputs**. The UI
has no form for `inputs.content` or `inputs.parameters`, so pipelines you run from the UI must discover their own
content (for example with **Azure Blob Input Discovery**) and must not declare `${inputs.<name>}` parameters. Use the
[API](09-api-reference.md#execution-contract) to pass specific documents or parameters.

The API accepts the execution (`202`), stores it in Cosmos DB as `pending`, and a durable runner in one of the API
replicas claims and runs it. If you have unsaved changes, the UI asks *Execute the pipeline anyway?*. The execution
runs the **approved** revision, not your unsaved canvas.

The execution dialog opens immediately and streams events (server-sent events over an authenticated `fetch`):

![Execution in progress](images/ui/execution-running.png)

1. **Overall status badge.** While the run is in progress, this badge can keep showing **PENDING**. Trust the
   per-executor statuses, and the badge updates when the run ends (see [Known issues](#known-issues-and-limitations)).
2. **Executor status.** Executors appear as they're invoked: *running*, then *completed* or *failed*.
3. **Events** tab with a live count.

When the stream ends, the dialog reloads the final record:

![Completed execution](images/ui/execution-completed.png)

1. Pipeline name and final status: **COMPLETED**, **FAILED** or **CANCELLED**.
2. Execution ID, start time and duration. Quote the execution ID when you look up logs or the result artifact.
3. **Executor Status** tab, one row per executor ID.
4. **Events** tab.
5. Click an executor to see its output.

| Execution status | Meaning |
|---|---|
| `pending` | Accepted and queued in Cosmos DB, waiting for a runner, or released during a scale-in |
| `running` | A runner holds the lease and is executing |
| `completed` | All executors finished. The result artifact has been written. |
| `failed` | An executor failed (with `fail_pipeline_on_error`), the run timed out, or it was abandoned after the maximum attempts |
| `cancelled` | Cancelled through the API (`POST /api/pipelines/executions/{id}/cancel`). The UI has no cancel button. |

Executor rows can also show `skipped` (for example when a condition isn't met). For the durability model behind these
states, see [Execution lifecycle and durability](09-api-reference.md#execution-lifecycle-and-durability).

## Review execution history, outputs and events

### Executor output

![Executor output](images/ui/executor-output.png)

1. Executor ID, status and timestamp.
2. **Output Data.** The content items as the executor emitted them: `id` (source, container, path), `data` (the
   fields executors added) and `executor_logs`.

Executor outputs and event payloads larger than 16 KiB (`EXECUTION_EVENT_MAX_BYTES`) are stored in the execution
record as
`{"truncated": true, "size_bytes": …, "note": "Full output is available in the execution result artifact."}`. That's
typical for extraction and AI executors. The full result of a completed execution is the immutable artifact
`content/executions/<execution-id>/result.json` in the deployment's storage account. The UI doesn't display or link
it. Read it with Storage RBAC (Storage Blob Data Reader), for example:

```bash
az storage blob download --auth-mode login --account-name <storage-account> \
  --container-name content --name executions/<execution-id>/result.json --file result.json
```

For example, the AI pipeline built for this guide (PDF Extractor → Text Summarizer → Entity Extraction, using the
deployment's default model) produced `data.summary` (a paragraph summary of the sample PDF) and `data.entities`
(`person`, `location`, `event` and other lists) in that file. See [Result artifact](09-api-reference.md#result-artifact).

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
2. **Pipeline card** with the last update, node count and connection count. Click it to load it.
3. **Delete** (trash icon) asks for confirmation. The API allows deletion only for `ContentFlow.Admin`, and returns
   `409` while a vault references the pipeline. Deleting a pipeline doesn't delete its execution records or result
   artifacts. Those follow the retention policy (`EXECUTION_RETENTION_DAYS`).

**New Pipeline** clears the canvas (and asks first if there are unsaved changes).

## Vaults: continuous processing

A vault binds a pipeline to the **worker**, which crawls the pipeline's first input executor on a schedule and
processes whatever it finds, with no user clicking **Execute**. Use vaults for "drop documents here and they get
processed" scenarios. Vaults are deployed with `DEPLOYMENT_PROFILE=full` (the default). For the architecture,
scheduling and failure handling, see [Worker and vaults](10-worker-and-vaults.md).

> [!IMPORTANT]
> The worker runs the pipeline's **current** definition, not the approved revision, and only checks the vault's
> `enabled` flag. Saving a change to a vault's pipeline changes production processing immediately. Treat the Author
> role on vault pipelines accordingly.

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

```bash
az storage blob upload --auth-mode login --account-name <storage-account> \
  --container-name content --name docs-demo/vault-inbox/sample.pdf --file sample.pdf
```

There's no working upload in the UI or the API (see [Known issues](#known-issues-and-limitations)). Use the Azure CLI,
Storage Explorer, Azure Data Factory or the upstream system that produces the documents. The uploading identity needs
**Storage Blob Data Contributor** on the account. In private mode it also needs network access to the storage account.

### 3. Create the vault

![Content Vaults page](images/ui/vaults-list.png)

1. **Create Vault.**
2. **Search** by name, description or tag.
3. The **pipeline** the vault is bound to.
4. **Edit** (on hover) changes the name, description, enabled state, output saving and tags. The bound pipeline can't
   be changed.
5. **Delete** (on hover). Requires `ContentFlow.Admin`. It deletes the vault, its execution records and its crawl
   checkpoints. Source documents and outputs in storage remain.
6. **View Executions.**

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
`polling_interval_seconds`. The builder writes the catalog default of 300. When the setting is absent, the worker
uses `DEFAULT_POLLING_INTERVAL_SECONDS` (60 in deployed environments).

### 4. Monitor crawls and processing

![Vault executions](images/ui/vault-executions.png)

1. Vault name, description, bound pipeline and tags.
2. **Latest Crawl Checkpoint.** The input executor, the source worker that crawled, and the crawl start time.
   The next crawl picks up only content modified after it.
3. **Time range.** The default is the **last 15 minutes**. Choose a longer range to see older runs.
4. **Auto-Refresh** reloads every 5 seconds.
5. A vault execution, expanded: one record per discovered **batch**, with status, number of items, timestamps and
   duration. Expanding a row shows the status message, error and worker IDs.
6. **View details** (eye icon).

Records with *N/A* items and the status message *No content discovered during execution* are "crawl finished"
markers. Blob discovery writes one at the end of every crawl, and you get several per interval when the worker
runs several source processes. They aren't errors.

![Vault execution details](images/ui/vault-execution-details.png)

1. Execution metadata: execution and task IDs, status, timestamps, duration and number of items.
2. **Source Worker ID.** The process that discovered the batch.
3. **Processing Worker ID.** The process that ran the pipeline on it.
4. **Content.** The processed items (canonical IDs listed, expandable JSON, copy button). With **Save Execution
   Output** off, this holds identifiers only.

In this run, two PDFs dropped under `docs-demo/vault-inbox/` were discovered and processed within about three
seconds of creating the vault, and the outputs were written under `docs-demo/output/vault/`.

## Knowledge graph (preview)

`/?view=graph` opens an interactive knowledge-graph explorer. It isn't linked from the navigation bar and it's a
**preview**: it shows static sample graphs bundled with the web app
([`src/data/knowledgeGraphData.ts`](../contentflow-web/src/data/knowledgeGraphData.ts)). It doesn't read from the
API or from the knowledge graph executors. Adding, editing or deleting nodes and relationships changes only the
in-browser view, and the download button exports the graph as JSON.

![Knowledge graph preview with sample data](images/ui/knowledge-graph.png)

To build real knowledge graphs from documents, use the knowledge graph executors (see
[AI analysis executors](executors/ai-analysis.md) and the knowledge graph scenario in
[Solution scenarios](15-solution-scenarios.md)).

## What each role can do

The UI reads the caller's roles from `GET /api/auth/me`. `ContentFlow.Admin` satisfies every check. The API enforces
every rule regardless of what the UI shows. Where the UI doesn't hide or disable an action, an unauthorized user gets
an error notification instead (for example *Insufficient permissions*).

| UI action | Reader | Operator | Author | Approver | Admin | UI behaviour without the role |
|---|:-:|:-:|:-:|:-:|:-:|---|
| See pipelines, vaults, executor palette | ✅ | ✅ | ✅ | ✅ | ✅ | Lists fail to load (no role at all) |
| Browse templates, edit on the canvas or in YAML (unsaved) | ✅ | ✅ | ✅ | ✅ | ✅ | Always available (local only) |
| **Save Pipeline** | | | ✅ | | ✅ | Button disabled, tooltip *Requires the ContentFlow.Author role* |
| **Approve** | | | | ✅ ¹ | ✅ ¹ | Button hidden |
| **Execute** | | ✅ | | | ✅ | Button disabled, tooltip *Requires the ContentFlow.Operator role* |
| **View Executions** and execution details | ✅ all | ✅ own | | | ✅ all | Button disabled when no visible executions |
| Delete a pipeline (Load dialog) | | | | | ✅ | Icon shown, error notification |
| **Create Vault**, edit a vault | | | ✅ | | ✅ | Buttons shown, error notification |
| Delete a vault | | | | | ✅ | Icon shown, error notification |
| Vault executions and checkpoints | ✅ | ✅ | ✅ | ✅ | ✅ | – |
| **System Health** details | ✅ | | | | ✅ | Services shown as *Offline* |

¹ Not for a revision they saved themselves, unless `PIPELINE_ALLOW_SELF_APPROVAL=true`.

Deployment switches also affect the builder. With `FEATURE_PIPELINE_AUTHORING_ENABLED=false`, **Save** is disabled
and **Approve** is hidden for everyone. With `FEATURE_VAULTS_ENABLED=false`, the vault API isn't exposed, but the
**Vaults** tab stays visible and shows *Failed to load vaults*.

Here's the builder for a user who holds only `ContentFlow.Reader`:

![Builder as seen by a Reader](images/ui/role-reader.png)

1. **Save Pipeline** is disabled.
2. **Execute** is disabled.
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
| *Failed to execute pipeline. Pipeline has no approved revision* / *Pipeline is disabled* | Governance checks | Approve a revision, or enable the pipeline in the save dialog |
| *Failed to execute pipeline. Missing required parameters…* | The pipeline declares `${inputs.*}` | Run it through the API with `inputs.parameters` |
| *Failed to execute pipeline. Rate limit exceeded* | More than `RATE_LIMIT_EXECUTE_PER_MINUTE` (30) executions per minute | Wait a minute |
| *Failed to delete pipeline. Pipeline is in use by vaults…* | A vault references the pipeline | Delete the vault first (Admin) |
| *Insufficient permissions* (any action) | Missing role | See [What each role can do](#what-each-role-can-do) |
| *Failed to load vault executions…* | API or vault feature unavailable | Check `FEATURE_VAULTS_ENABLED` and the API |

Failed executions show the error in the execution dialog (with error type, message and stack trace in the failing
executor's output and in the Events tab) and in the first 100 characters of the history row. For deeper diagnosis,
use the execution ID with the queries in [Operations](11-operations.md) and see
[Troubleshooting](14-troubleshooting.md#web-ui).

## Tips

**Canvas and YAML round-tripping.** The canvas models executors and plain connections only. **Apply Changes**
keeps the `pipeline` name, description, executors (ID, name, type, position, description, settings) and edges.
It **drops** everything else: `execution_sequence`, variables, conditional edge conditions, `wait_strategy: any`
and any other top-level keys. Edges come back as `sequential`, `parallel` or `join`. If a pipeline uses those
features, author and save it as YAML through the [API](09-api-reference.md#create-or-update-a-pipeline) and don't
re-save it from the builder. See [Pipeline authoring](06-pipeline-authoring.md).

**Review the YAML before saving.** The dialogs write every setting (including empty strings and pre-filled numbers).
A quick look at the YAML view catches `max_tokens: 16`, wrong input fields and literal values before the API does.

**Use environment references.** `${BLOB_STORAGE_ACCOUNT_NAME}`, `${AZURE_OPENAI_ENDPOINT}` and other `${ENV_VAR}`
references resolve in the API and worker containers. Secrets belong in Key Vault as `${keyvault:<name>}`. That keeps
one pipeline definition portable across dev, test and production.

**Know which revision runs.** API executions run the approved snapshot (`approved_revision`). Vaults run the current
definition. The header badges (*Revision N*, *Draft (revision M approved)*) tell you which is which.

**Approval checklist.** Before approving, open the YAML view and check the input location (container and prefix), the
output destinations, AI model and endpoint settings, and that secrets are references. Approval is the control point
that makes a definition executable by Operators.

**Demo flow.** Upload a sample PDF to the input prefix first. Then Templates → *PDF Document Extraction* → adapt the
settings → Save → Approve → Execute → open an executor's output → show the events → show `result.json` in Storage.
The whole loop takes a few minutes. For a scripted 30-minute storyline, see
[Solution overview](01-solution-overview.md#running-a-demo).

## Known issues and limitations

Observed with the current code. Plan around them in demos and pilots.

| Area | Behaviour | Workaround |
|---|---|---|
| Vault upload | The vault "Upload content" dialog in the code base ([`UploadContentDialog.tsx`](../contentflow-web/src/components/vaults/UploadContentDialog.tsx)) only simulates progress and randomly marks about 10% of files as failed. It isn't wired into the current Vaults page, and the API has no upload endpoint. | Put files in the input executor's storage path with Azure tools or upstream systems |
| Execute inputs | **Execute** always sends empty `inputs`. You can't choose documents or fill `${inputs.*}` parameters in the UI. | Use discovery executors, or call the API |
| AI executor defaults | The configuration dialog pre-fills numeric settings without defaults with their minimum (`temperature: 0`, `max_tokens: 16`) | Remove them in the YAML view before saving |
| Templates | Templates leave required, environment-specific settings empty, and some need services not deployed by default (Document Intelligence endpoint, Azure AI Search) | Adapt the settings before saving (see [Start from a template](#start-from-a-template)) |
| YAML round trip | **Apply Changes** drops `execution_sequence`, variables and conditional edges | Manage such pipelines as YAML through the API |
| Pipelines created through the API | A pipeline saved without UI `nodes` (YAML only) doesn't render on the canvas. The builder stays empty, and the browser console shows a script error. | View and edit such pipelines through the API, or recreate them in the builder |
| Node delete after Apply | After **Apply Changes**, the × button on nodes doesn't delete them | Select the node and press **Delete** |
| Live status badge | The overall badge in the execution dialog can show **PENDING** while executors are running. It's corrected when the run ends. | Use the per-executor statuses |
| Result artifact | The UI doesn't show `outputs` or link `result.json`. Large executor outputs show as `truncated`. | Read `content/executions/<id>/result.json` from Storage |
| Cancel | No cancel button | `POST /api/pipelines/executions/{id}/cancel` |
| Save dialog | **Version** isn't stored. **Retries** and **Retry Delay** are stored but not used by the runner. | Use tags or the description for versioning |
| Role hints | Delete, Create Vault and Edit vault aren't hidden for users without the role. Approve is shown to authors even when self-approval is disabled. | The API rejects them with a clear message |
| Vault list time range | The vault executions view defaults to the last 15 minutes | Choose *All* or a longer range |
| Templates page | No navigation bar | **Create from Scratch** or browser back |
| Knowledge graph | Sample data only, not persisted, not in the navigation bar | Preview only |
| External assets | The YAML editor (Monaco) loads from `cdn.jsdelivr.net`, and fonts come from Google Fonts. The CSP allows both. | In locked-down networks (for example a private-mode jumpbox without internet egress), the YAML editor won't load. Allow these hosts or author YAML through the API. |
| Sessions | Tokens live in `sessionStorage`. A new tab or browser restart signs in again (usually silently with SSO). | – |

## Run the UI locally

To run the web app against a local API (development mode, no sign-in) or against a deployed API with Entra sign-in,
follow [Local development: run the web app](13-local-development.md#run-the-web-app). In short:

```bash
cd contentflow-web
npm ci
VITE_API_BASE_URL=http://localhost:8090/api/ VITE_AUTH_ENABLED=false npm run dev   # http://localhost:8080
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
