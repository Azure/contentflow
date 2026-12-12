# ContentFlow documentation

Documentation for **ContentFlow**, an Azure solution accelerator for governed, AI-powered document and content
processing pipelines. It is written for **Cloud Solution Architects** who position, demo, deploy, secure, operate and
extend ContentFlow with customers, and is equally useful for the engineers who build on it.

## Start here

| I want to… | Read |
|---|---|
| Understand and position the solution | [Solution overview](01-solution-overview.md) → [Architecture](02-architecture.md) |
| Deploy it (basic or private networking, Bicep or Terraform) | [Deployment guide](03-deployment-guide.md) → [Configuration reference](12-configuration-reference.md) |
| Answer security and compliance questions | [Security and enterprise readiness](04-security.md) |
| Demo it | [Solution overview — demo](01-solution-overview.md#running-a-demo) → [Web UI guide](05-web-ui-guide.md) → [Solution scenarios](15-solution-scenarios.md) |
| Build pipelines | [Pipeline authoring](06-pipeline-authoring.md) → [Executor reference](07-executor-reference.md) → [Solution scenarios](15-solution-scenarios.md) |
| Extend it with new processing steps | [Custom executors](08-custom-executors.md) → [Local development](13-local-development.md) |
| Integrate it with applications | [API reference](09-api-reference.md) |
| Process content continuously | [Worker and vaults](10-worker-and-vaults.md) |
| Run it in production | [Operations](11-operations.md) → [Troubleshooting](14-troubleshooting.md) |

## Documents

| # | Document | Contents |
|---|---|---|
| 01 | [Solution overview](01-solution-overview.md) | What ContentFlow is, capabilities, use cases, positioning, limitations, demo and PoC plans |
| 02 | [Architecture](02-architecture.md) | Components, Azure resources, request and data flows, pipeline engine, durable execution, network topologies, design decisions |
| 03 | [Deployment guide](03-deployment-guide.md) | Planning, prerequisites, Bicep or Terraform, basic and private modes, hub options, zone redundancy, Entra setup, verification, day-2, CI/CD, teardown, cost |
| 04 | [Security and enterprise readiness](04-security.md) | Authentication, roles, governance, secrets, RBAC, network, data protection, audit, F-01–F-16 mapping, known limitations |
| 05 | [Web UI guide](05-web-ui-guide.md) | Using the web app, with screenshots |
| 06 | [Pipeline authoring](06-pipeline-authoring.md) | YAML schema, ordering, parallelism, conditions, loops, document sets, placeholders, error handling, testing |
| 07 | [Executor reference](07-executor-reference.md) | How executors work and the full catalog, with one page per category: [input](executors/input.md), [extraction](executors/extraction.md), [AI analysis](executors/ai-analysis.md), [transformation](executors/transformation.md), [output](executors/output.md), [control flow](executors/control-flow-and-pipelines.md), [document sets](executors/document-sets.md) |
| 08 | [Custom executors](08-custom-executors.md) | Building, registering, testing and shipping your own executors |
| 09 | [API reference](09-api-reference.md) | Authentication, role matrix, every endpoint, execution contract, errors, end-to-end examples |
| 10 | [Worker and vaults](10-worker-and-vaults.md) | Continuous processing: discovery, queueing, locks, checkpoints, vault lifecycle, scaling, failures |
| 11 | [Operations](11-operations.md) | Monitoring, KQL queries, alerts, scaling, durability, retention, backup, upgrades, runbooks |
| 12 | [Configuration reference](12-configuration-reference.md) | Every azd variable, API, worker, web and library setting; App Configuration layout and precedence |
| 13 | [Local development](13-local-development.md) | Environment setup, running each service, tests, dependency audits, conventions |
| 14 | [Troubleshooting](14-troubleshooting.md) | Deployment, private networking, API, pipeline, UI, worker and local-development issues |
| 15 | [Solution scenarios](15-solution-scenarios.md) | Ten end-to-end scenarios with architecture, pipeline YAML and customization tips |

## Glossary

| Term | Meaning |
|---|---|
| **Pipeline** | A YAML definition of executors and their order. Stored with revisions in Cosmos DB |
| **Executor** | A processing step (extract, analyse, transform, output…) implemented in Python and registered in the executor catalog |
| **Executor catalog** | [`executor_catalog.yaml`](../contentflow-lib/executor_catalog.yaml): the executors the API and UI offer, with settings schemas |
| **Content item** | The unit of work flowing through a pipeline: identifier, `data`, `summary_data`, executor logs |
| **Revision** | A saved version of a pipeline definition; must be approved before it can be executed |
| **Execution** | One on-demand run of an approved pipeline revision through the API |
| **Result artifact** | Immutable `executions/<id>/result.json` written at the end of an execution |
| **Vault** | A binding of a pipeline to a content source for continuous processing by the worker |
| **Input executor** | An executor that discovers content (for example in Blob Storage); used by vaults |
| **Basic / private mode** | The two deployment modes: public endpoints with Entra ID, or private endpoints in a VNet |
| **Hub** | The connectivity VNet in private mode: created (Bastion, jumpbox) or an existing Azure Landing Zone hub |
| **EasyAuth** | Azure Container Apps built-in authentication, used in front of the API and the web app |
| **Workload identity** | The user-assigned managed identity (`id-<token>`) the API and worker use to reach Azure services |

## Where the previous documentation went

The component READMEs now summarise each component and link here. Their content was merged as follows:

| Previous file | Now in |
|---|---|
| `README.md` (root) | [Solution overview](01-solution-overview.md), [Architecture](02-architecture.md) |
| `infra/README.md` | [Deployment guide](03-deployment-guide.md), [Configuration reference](12-configuration-reference.md), [Troubleshooting](14-troubleshooting.md) |
| `docs/enterprise-readiness.md` | [Security and enterprise readiness](04-security.md), [Operations](11-operations.md) |
| `contentflow-api/README.md`, `contentflow-web/src/lib/api/README.md` | [API reference](09-api-reference.md), [Configuration reference](12-configuration-reference.md) |
| `contentflow-worker/README.md` | [Worker and vaults](10-worker-and-vaults.md) |
| `contentflow-web/README.md` | [Web UI guide](05-web-ui-guide.md), [Local development](13-local-development.md) |
| `contentflow-lib/README.md` | [Pipeline authoring](06-pipeline-authoring.md), [Executor reference](07-executor-reference.md), [Local development](13-local-development.md) |
| `contentflow-lib/CustomExecutor.md` | [Custom executors](08-custom-executors.md) |
| `contentflow-lib/samples/README.md`, `PARALLEL_WORKFLOWS_GUIDE.md`, sample READMEs | [Pipeline authoring](06-pipeline-authoring.md), [Solution scenarios](15-solution-scenarios.md) |
| `contentflow-lib/contentflow/executors/experimental/README.md` | [Executor reference](07-executor-reference.md) |

## Conventions

- Settings, endpoints and defaults in these documents were checked against the code at the time of writing. When a
  document and the code disagree, the code wins — please open an issue.
- Placeholders: `<env-name>` (azd environment), `<token>` (resource name suffix), `<api-client-id>` (API app
  registration), `<storage-account>`, `<tenant-id>`.
- Diagrams are Mermaid and render on GitHub.
