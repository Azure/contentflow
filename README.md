<p align="center">
    <h1 align="left" style="font-size:3em;">
    <picture>
    <img src="./contentflow-web/public/contentflow.svg" alt="ContentFlow Logo" style="width:34px;" />
    </picture>
    ContentFlow
    </h1>
</p>

> **Governed, AI-powered document and content processing pipelines on Azure, orchestrated by Microsoft Agent Framework**

[![Azure](https://img.shields.io/badge/Azure-Powered-0078D4?logo=microsoft-azure)](https://azure.microsoft.com)
[![Python 3.12+](https://img.shields.io/badge/Python-3.12+-3776ab?logo=python)](https://www.python.org)
[![TypeScript](https://img.shields.io/badge/TypeScript-6-3178c6?logo=typescript)](https://www.typescriptlang.org)
[![FastAPI](https://img.shields.io/badge/FastAPI-Modern_API-009485)](https://fastapi.tiangolo.com)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

---

## What is ContentFlow?

ContentFlow turns unstructured content — PDFs, Office documents, spreadsheets, web pages — into structured, enriched
data through **pipelines** assembled from reusable **executors**: extract, chunk, analyse with Azure OpenAI and Content
Understanding, transform and write to Blob Storage or Azure AI Search. Pipelines are built visually or in YAML,
versioned and approved, and run **on demand** through a durable REST API or **continuously** over a content source.

<p align="center">
    <picture>
      <img src="./assets/ContentFlow-Intro.gif" alt="ContentFlow Intro" style="width:800px;height:auto;" />
    </picture>
</p>

## Key features

- **37 catalogued executors** — PDF, Word, PowerPoint, Excel, CSV, web pages, Azure AI Document Intelligence, Azure
  Content Understanding, summarization, entity/keyword extraction, classification, PII and language detection,
  translation, embeddings, chunking, field mapping, document-set comparison, Blob and AI Search outputs
- **Pipeline builder** — visual canvas and YAML editor, template gallery, schema-driven executor forms
- **Workflow patterns** — sequential and parallel steps, fan-in, per-item conditions, loops, document sets
- **Durable execution** — `202 Accepted` API with idempotency, lease-based recovery and immutable result artifacts
- **Continuous processing** — vaults watch a source and process new content through a queue-based worker
- **Enterprise ready** — Microsoft Entra ID on every call with app roles, Container Apps authentication, revisions
  with approval and separation of duties, Key Vault secret references, private networking with Azure Landing Zones,
  zone redundancy, audit events and alerts
- **Extensible** — add your own executors in Python and register them in the catalog

## Quick start

Prerequisites: an Azure subscription (Owner, or Contributor + User Access Administrator), permission to create Entra
app registrations, the [Azure CLI](https://learn.microsoft.com/cli/azure/install-azure-cli),
the [Azure Developer CLI](https://learn.microsoft.com/azure/developer/azure-developer-cli/install-azd) and Python 3.10+.
Docker isn't required: images are built in Azure Container Registry.

```bash
git clone https://github.com/Azure/contentflow
cd contentflow
az login && azd auth login
azd env new <env-name>
azd env set AZURE_LOCATION westus3
azd env set AZURE_AI_FOUNDRY_LOCATION westus3
azd up                      # basic mode: public endpoints protected by Entra ID

# Private networking (private endpoints, internal Container Apps, created or existing hub):
# azd env set DEPLOYMENT_MODE private
```

Then open the `WEB_ENDPOINT` printed by azd and sign in. See the **[Deployment guide](docs/03-deployment-guide.md)**
for planning, private mode, zone redundancy, verification and teardown.

## Documentation

All documentation lives in **[docs/](docs/README.md)**:

| | |
|---|---|
| [Solution overview](docs/01-solution-overview.md) | Capabilities, use cases, positioning, demo and PoC plans |
| [Architecture](docs/02-architecture.md) | Components, Azure resources, flows, design decisions |
| [Deployment guide](docs/03-deployment-guide.md) | Basic and private modes, Entra setup, verification, cost |
| [Security and enterprise readiness](docs/04-security.md) | Identity, roles, governance, secrets, network, audit |
| [Web UI guide](docs/05-web-ui-guide.md) | Using the web app, with screenshots |
| [Pipeline authoring](docs/06-pipeline-authoring.md) | YAML model, parallelism, conditions, placeholders, testing |
| [Executor reference](docs/07-executor-reference.md) | Every executor with settings and examples |
| [Custom executors](docs/08-custom-executors.md) | Extend ContentFlow with your own steps |
| [API reference](docs/09-api-reference.md) | Endpoints, roles, execution contract, examples |
| [Worker and vaults](docs/10-worker-and-vaults.md) | Continuous processing |
| [Operations](docs/11-operations.md) | Monitoring, alerts, scaling, runbooks |
| [Configuration reference](docs/12-configuration-reference.md) | Every setting |
| [Local development](docs/13-local-development.md) | Run and test locally |
| [Troubleshooting](docs/14-troubleshooting.md) | Common problems and fixes |
| [Solution scenarios](docs/15-solution-scenarios.md) | End-to-end scenarios with pipelines |

## Repository structure

| Folder | Contents |
|---|---|
| [`contentflow-lib/`](contentflow-lib/README.md) | Core library: pipeline engine, executors, executor catalog, samples |
| [`contentflow-api/`](contentflow-api/README.md) | FastAPI service: pipelines, governance, durable execution, vaults |
| [`contentflow-worker/`](contentflow-worker/README.md) | Continuous processing engine for vaults |
| [`contentflow-web/`](contentflow-web/README.md) | React web app: pipeline builder, templates, executions, vaults |
| [`infra/`](infra/README.md) | Bicep templates and azd hooks |
| [`docs/`](docs/README.md) | Documentation |

## Contributing

We welcome contributions. Fork the repository, create a feature branch, add tests for your change, and open a pull
request. CI runs the library and API tests, dependency audits, the web type check and build, and a Bicep build. See
[Local development](docs/13-local-development.md).

This project has adopted the [Microsoft Open Source Code of Conduct](CODE_OF_CONDUCT.md). To report a security issue,
see [SECURITY.md](SECURITY.md).

## License

This project is licensed under the MIT License — see [LICENSE](LICENSE).
