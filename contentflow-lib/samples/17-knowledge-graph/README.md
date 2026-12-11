# Sample: knowledge graph extraction

Extracts entities and relationships from the PDFs in `99-assets` as graph JSON with `azure_openai_agent`
(`parse_response_as_json: true`) and merges the per-document graphs into `output/knowledge_graph.json` (nodes
with deterministic ids `<type>:<name>`, de-duplicated edges with evidence). Load the file into the graph store of
your choice (Azure Cosmos DB for Apache Gremlin, Microsoft Fabric, …).

**Prerequisites:** `AZURE_OPENAI_ENDPOINT` (optionally `AZURE_OPENAI_DEPLOYMENT_NAME`) in `samples/.env`;
`az login` with *Azure AI User* (or *Cognitive Services OpenAI User*).

```bash
conda activate contentflow
cd contentflow-lib/samples/17-knowledge-graph
python build_knowledge_graph.py
```

The library also contains preview Gremlin executors (`contentflow/executors/knowledge_graph_*.py`). They import,
but they are not registered in the executor catalog and are not supported in deployed pipelines.

> **Documentation:** [Knowledge graph scenario](../../../docs/15-solution-scenarios.md#6-knowledge-graph-extraction)
