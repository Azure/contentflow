# Sample: Azure Content Understanding

Analyses a document with an Azure AI Content Understanding prebuilt analyzer
(`azure_content_understanding_extractor`, default `prebuilt-documentSearch`) and maps the markdown and page text
with `field_mapper`. The full service response is stored in `data.content_understanding_result`.

**Prerequisites:** `AZURE_CONTENT_UNDERSTANDING_ENDPOINT` in `samples/.env` (a Foundry / AI Services endpoint with
Content Understanding and its completion and embedding model deployments) and `az login` with the *Azure AI User*
(or *Cognitive Services User*) role. For key authentication set
`content_understanding_credential_type: azure_key_credential` and `content_understanding_subscription_key`.

```bash
conda activate contentflow
cd contentflow-lib/samples/08-content-understanding
python run.py        # writes output/ (git-ignored)
```

> **Documentation:** [Content Understanding scenario](../../../docs/15-solution-scenarios.md#4-content-understanding-extraction) ·
> [Extraction executors](../../../docs/executors/extraction.md#azure-content-understanding-extractor-azure_content_understanding_extractor)
