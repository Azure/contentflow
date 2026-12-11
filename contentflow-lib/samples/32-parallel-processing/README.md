# Sample: parallel AI analysis

Extracts `99-assets/sample.pdf` and fans out to four AI executors that run in parallel — summary, entities,
keywords and language — each writing its own output field; `fan_in_aggregator` joins the branches into one item.
The branches use `fail_pipeline_on_error: false`, so a failing branch marks the item instead of failing the run.

**Prerequisites:** `AZURE_OPENAI_ENDPOINT` (optionally `AZURE_OPENAI_DEPLOYMENT_NAME`) in `samples/.env`;
`az login` with *Azure AI User* (or *Cognitive Services OpenAI User*).

```bash
conda activate contentflow
cd contentflow-lib/samples/32-parallel-processing
python parallel_example.py
```

A local fan-out/fan-in example without Azure is [`../fan_out_fan_in.yaml`](../fan_out_fan_in.yaml).

> **Documentation:** [Parallel processing](../../../docs/06-pipeline-authoring.md#parallel-processing-fan-out-and-fan-in)
