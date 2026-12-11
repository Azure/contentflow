# Sample: conditional routing

`content_classifier` labels each PDF; **conditional edges** then send every item only to the branch whose
condition matches it — invoice field extraction or contract review — and the `default: true` target receives the
items that match no condition (summary only). Every branch receives a (possibly empty) list, so the join into
`fan_in_aggregator` completes and every document comes out once.

**Prerequisites:** `AZURE_OPENAI_ENDPOINT` (optionally `AZURE_OPENAI_DEPLOYMENT_NAME`) in `samples/.env`;
`az login` with *Azure AI User* (or *Cognitive Services OpenAI User*).

```bash
conda activate contentflow
cd contentflow-lib/samples/44-conditional-routing
python conditional_example.py
```

Without Azure, run the file-type variant (conditional edges into sub-pipelines):
`cd .. && python run_patterns.py conditional_routing`.

> **Documentation:** [Conditional edges](../../../docs/06-pipeline-authoring.md#conditional-edges) ·
> [Routing scenario](../../../docs/15-solution-scenarios.md#10-conditional-routing)
