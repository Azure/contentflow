# Solution overview

ContentFlow is an Azure solution accelerator for building governed, AI-powered document and content processing
pipelines. This document explains what it is, the problems it solves, what is included, how to position it with
customers, and how to run a demo and a proof of concept.

## Contents

- [What ContentFlow is](#what-contentflow-is)
- [Customer problems it addresses](#customer-problems-it-addresses)
- [Capabilities](#capabilities)
- [How it works](#how-it-works)
- [What's in the accelerator](#whats-in-the-accelerator)
- [Use cases](#use-cases)
- [Positioning](#positioning)
- [Enterprise readiness](#enterprise-readiness)
- [Scope and limitations](#scope-and-limitations)
- [Running a demo](#running-a-demo)
- [Running a proof of concept](#running-a-proof-of-concept)

<p align="center">
  <img src="../assets/ContentFlow-Intro.gif" alt="ContentFlow introduction" width="800" />
</p>

## What ContentFlow is

ContentFlow turns unstructured content — PDFs, Office documents, spreadsheets, web pages — into structured,
enriched data through **pipelines** assembled from reusable **executors** (extract, chunk, analyse with AI, transform,
write). Pipelines are declared in YAML or built visually, versioned and approved, and then run on Azure:

- **on demand** through a REST API (`202 Accepted`, durable, idempotent), for example called by a business
  application for each case or document, or
- **continuously** through *vaults*, which watch a storage location and process new content as it arrives.

It runs entirely in the customer's subscription on Azure Container Apps, Cosmos DB, Blob Storage, Key Vault and Azure
AI Foundry (Azure OpenAI and Content Understanding), uses Microsoft Entra ID everywhere, and is orchestrated by the
[Microsoft Agent Framework](https://github.com/microsoft/agent-framework).

## Customer problems it addresses

| Problem | How ContentFlow helps |
|---|---|
| Every document-processing project rebuilds the same plumbing (ingest, extract, chunk, call AI, store, monitor) | 37 catalogued executors and templates cover the common steps; projects configure rather than code |
| AI prototypes don't pass security review | Entra ID on every call, app roles, approval workflow, Key Vault references, private networking, audit events |
| Business rules for documents change often | Declarative pipelines with revisions; changes go through approval without redeploying code |
| Heterogeneous formats and sources | Extractors for PDF, Word, PowerPoint, Excel, CSV, web pages; Document Intelligence and Content Understanding for complex layouts |
| RAG and search indexes need consistent, repeatable ingestion | Chunking, embeddings and AI Search output executors, runnable continuously over a source |
| Processing must be reliable and auditable | Durable executions with leases and recovery, immutable result artifacts, execution history |

## Capabilities

| Area | Highlights |
|---|---|
| Content extraction | PDF (PyMuPDF), Word, PowerPoint, Excel, CSV, Azure AI Document Intelligence (layout, tables, OCR), Azure Content Understanding, web scraping (Playwright) |
| AI analysis | Summarization, entity and keyword extraction, sentiment, classification, PII detection, language detection, translation, free-form Azure OpenAI agent, embeddings — all with configurable prompts and the deployment's default model |
| Transformation | Recursive text chunking, table row splitting, field mapping and selection, Cosmos DB lookups, GPT-RAG index document shaping |
| Multi-document | Document sets, cross-document comparison and field aggregation |
| Workflow | Sequential and parallel steps, fan-in, per-item conditions, `for_each_content` loops, sub-pipelines (library) |
| Outputs | Blob Storage (JSON per item, execution-scoped paths) and Azure AI Search indexes |
| Authoring | Visual builder (React Flow canvas) and YAML editor, template gallery, executor catalog with forms generated from schemas |
| Governance | Revisions, approval with separation of duties, roles, audit trail |
| Execution | On-demand API with idempotency and result artifacts; continuous vault processing via a queue-based worker |
| Extensibility | Custom executors in Python registered in a YAML catalog ([guide](08-custom-executors.md)) |
| Deployment | One-command `azd up`; basic or private networking; zone redundancy; Container Apps authentication |

The full list is in the [Executor reference](07-executor-reference.md).

## How it works

```mermaid
flowchart LR
    src["Content<br/>(Blob Storage,<br/>web, uploads)"] --> run
    subgraph run["ContentFlow pipeline (YAML)"]
        direction LR
        e1["Retrieve /<br/>discover"] --> e2["Extract<br/>(PDF, Office,<br/>Doc Intelligence)"] --> e3["Transform<br/>(chunk, map)"] --> e4["Analyse with AI<br/>(summarize, classify,<br/>extract entities)"] --> e5["Output<br/>(Blob, AI Search)"]
    end
    run --> out["Structured results,<br/>indexes, downstream apps"]
    gov["Author → Approver<br/>(revision approval)"] -.-> run
    caller["Business app or user<br/>(Entra token)"] -- "execute (202)" --> run
```

1. An **Author** builds a pipeline from a template or from scratch, in the canvas or YAML, and saves it (a new
   revision).
2. An **Approver** reviews and approves the revision.
3. An **Operator** (a user or a calling application) executes it with references to the content and optional
   parameters, gets `202 Accepted` and polls for the result — or a **vault** runs it continuously over a source.
4. Results land in the configured outputs and in an immutable result artifact; status, events and audit trail are
   kept per execution.

Architecture details: [Architecture](02-architecture.md).

## What's in the accelerator

| Component | Description |
|---|---|
| `contentflow-lib` | Python library: pipeline engine, executors, executor catalog, 25+ runnable samples |
| `contentflow-api` | FastAPI service: pipelines, governance, durable execution, vaults, executor catalog |
| `contentflow-worker` | Continuous processing engine for vaults |
| `contentflow-web` | Web UI: pipeline builder, templates, executions, vaults |
| `infra` | Bicep + azd: basic and private deployment modes, Entra automation, least-privilege RBAC, alerts |
| `docs` | This documentation |
| `.github` | CI and CodeQL workflows; a Copilot agent and skill that help build custom executors |

## Use cases

| Use case | Typical pipeline | Scenario guide |
|---|---|---|
| Knowledge base / RAG ingestion | Discover → extract → chunk → embed → AI Search | [GPT-RAG ingestion](15-solution-scenarios.md#1-gpt-rag-ingestion-into-azure-ai-search) |
| Document intake and triage (claims, applications, contracts) | Retrieve → extract → classify → extract entities → route by condition → output | [Document analysis](15-solution-scenarios.md#3-document-analysis-with-ai-executors), [Conditional routing](15-solution-scenarios.md#10-conditional-routing) |
| Structured field extraction from complex forms | Content Understanding or Document Intelligence → field mapping → output | [Content Understanding](15-solution-scenarios.md#4-content-understanding-extraction) |
| Spreadsheet and table processing | Excel/CSV extraction → row splitting → per-row AI enrichment | [Spreadsheets](15-solution-scenarios.md#5-spreadsheet-and-table-processing) |
| Comparing document versions or sets | Document set → per-document extraction → cross-document comparison | [Document sets](15-solution-scenarios.md#8-document-set-comparison) |
| PII discovery and compliance review | Extract → PII detection → report | [Executor reference — PII](executors/ai-analysis.md) |
| Web content monitoring | Web scraper → summarise/classify → output | [Web scraping](15-solution-scenarios.md#7-web-scraping-and-monitoring) |
| Knowledge graph extraction | Extract → entity/relationship extraction → output | [Knowledge graph](15-solution-scenarios.md#6-knowledge-graph-extraction) |

## Positioning

ContentFlow complements Azure services rather than replacing them: it orchestrates Document Intelligence, Content
Understanding, Azure OpenAI and AI Search with governance and operations around them.

| If the customer needs… | Consider | Where ContentFlow fits |
|---|---|---|
| Field extraction from one document type | Azure Content Understanding or Document Intelligence directly | ContentFlow adds multi-step processing, AI enrichment, governance and continuous ingestion around them |
| Indexing content into AI Search with built-in skills | AI Search indexers and skillsets, or the [GPT-RAG](https://github.com/Azure/GPT-RAG) ingestion | ContentFlow when ingestion needs custom steps, approvals, multiple outputs or per-request execution |
| Low-code integration workflows | Logic Apps, Power Automate | Call ContentFlow from them (app-only token, execute API) for the document-processing part |
| Large-scale data engineering | Microsoft Fabric, Azure Data Factory, Databricks | ContentFlow for document-centric AI processing; hand structured outputs to the data platform |
| A fully custom agentic application | Microsoft Agent Framework / Foundry Agent Service directly | ContentFlow is a ready-made, governed application on the same framework |

Conversation starters: Which documents and how many per day? Who changes the processing rules, and who approves
changes? What must stay inside the network? Where should results go? What's the acceptable latency per document?

## Enterprise readiness

| Concern | Answer |
|---|---|
| Identity | Microsoft Entra ID for users and workloads; no keys between components |
| Authorization | Five app roles; operators see only their own executions |
| Change control | Revisions, approval, separation of duties, audit trail |
| Secrets | Key Vault references only; literal credentials rejected |
| Network | Private mode: private endpoints, internal Container Apps, hub-and-spoke with Azure Landing Zones |
| Resilience | Durable executions; optional zone redundancy; Cosmos DB continuous backup |
| Operations | Application Insights, Log Analytics, alert rules, health probes |
| Supply chain | CI with tests and dependency audits, CodeQL; images built in the customer's registry |

Details and the review findings mapping: [Security and enterprise readiness](04-security.md).

## Scope and limitations

Set expectations early:

- **Single region.** No multi-region failover; recovery is redeploy + restore.
- **AI Search isn't deployed.** Output executors write to an AI Search service the customer provides.
- **Vault governance.** Vaults run a pipeline's current definition, not the approved revision
  ([details](04-security.md#governance-gaps-to-plan-for)).
- **Uploads are for working sets, not bulk ingestion.** The UI and API upload up to `UPLOAD_MAX_FILES` (20) files of
  up to `UPLOAD_MAX_FILE_BYTES` (100 MiB) per request, within the Container Apps ingress request timeout (about
  4 minutes). Load large volumes into the watched storage path with Azure tools or upstream systems.
- **Discovery pipelines ignore selected documents.** A pipeline that starts with `azure_blob_input_discovery` finds
  its own content; to process specific documents, use a pipeline that starts with a content retriever (the
  *Extract Selected PDFs* template).
- **Single tenant per deployment.** One deployment serves one organisation; isolate business units with separate
  deployments or containers.
- **Throughput** is bounded by the AI model capacity deployed and the Container Apps replica settings; size them for
  the workload ([Operations — Scaling](11-operations.md#scaling)).
- **Experimental executors** (`contentflow/executors/experimental`, knowledge-graph modules) aren't in the catalog and
  aren't supported in deployed environments.

## Running a demo

A 30-minute demo on a basic-mode deployment ([Deployment guide](03-deployment-guide.md#basic-mode)). Before the demo,
upload two or three sample PDFs from [`contentflow-lib/samples/99-assets`](../contentflow-lib/samples/99-assets/) to a
demo prefix in the `content` container (`az storage blob upload --auth-mode login …`): the UI's **Execute** sends no
inputs, so the demo pipeline discovers its documents itself.

1. **Context (3 min).** The problem: document processing projects rebuild the same plumbing and stall in security
   review. Show the architecture slide ([Architecture](02-architecture.md#architecture-at-a-glance)).
2. **Sign-in and roles (3 min).** Open the web app; Entra sign-in; explain the five roles.
3. **Template to pipeline (8 min).** Templates gallery → **PDF Document Extraction** → open in the builder → adapt it
   as described in [Start from a template](05-web-ui-guide.md#start-from-a-template) (discovery prefix, PDF Extractor
   instead of Document Intelligence, output path) → show an executor's configuration form and the YAML view → save
   (revision 1). Optionally add a **Text Summarizer** step and remove the pre-filled `max_tokens` in the YAML view.
4. **Governance (4 min).** Show the draft state, approve (as an Approver), explain separation of duties and that the
   approved snapshot is what runs.
5. **Execute (6 min).** Execute; watch the executor statuses and events; open an executor's output (extracted text,
   chunks, summary). Show `executions/<id>/result.json` in Storage and explain the API path for applications
   (`inputs.content`, `202` + polling).
6. **Enterprise story (6 min).** Key Vault references (try saving a literal key — rejected), private mode diagram,
   audit query in Application Insights.

Screens and steps: [Web UI guide](05-web-ui-guide.md); its [known issues](05-web-ui-guide.md#known-issues-and-limitations)
list what to avoid in a live demo.

## Running a proof of concept

| Phase | Activities | Output |
|---|---|---|
| Discovery (week 0) | Documents, volumes, rules, outputs, security and network requirements, success criteria | Scoped use case and acceptance criteria |
| Deploy (day 1) | Basic mode in a sandbox subscription (or private mode if required); assign roles | Working environment |
| Build (week 1) | Start from a template or scenario; tune prompts and settings on a representative sample; add custom executors if needed | Approved pipeline(s) |
| Evaluate (week 2) | Run the evaluation set; measure accuracy, latency, cost per document; test failure handling | Evaluation report |
| Harden (week 3+) | Private mode, zone redundancy decision, integration via the execute API, alerting, runbooks | Production plan |

Use the [Deployment checklist](03-deployment-guide.md#deployment-checklist) and the
[Production security checklist](04-security.md#production-security-checklist) to close the PoC.
