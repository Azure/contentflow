# Sample: nested sub-pipelines

`nested_subpipelines.yaml` declares two sub-pipelines under the main pipeline's `subpipelines:` key:
`process_document` (extract → text → call `chunk_text`) and `chunk_text` (chunker). The main pipeline calls
`process_document` for the batch; the step after a sub-pipeline runs once per batch. Because the sub-pipelines are
inside the `pipeline:` definition, the same YAML runs in the library, through the API and in a vault.
Runs locally, no Azure needed.

```bash
conda activate contentflow
cd contentflow-lib/samples/19-sub-pipelines
python run.py        # writes output/nested_subpipeline_result.json (git-ignored)
```

> **Documentation:** [Sub-pipelines](../../../docs/06-pipeline-authoring.md#subpipeline) ·
> [Control-flow executors](../../../docs/executors/control-flow-and-pipelines.md#sub-pipeline-subpipeline)
