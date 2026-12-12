# Parallel workflows

ContentFlow parallelises at three levels; all of them are configured in pipeline YAML:

| Level | How | Example |
|---|---|---|
| Inside an executor | `max_concurrent` items at a time (`ParallelExecutor`-based executors) | every extractor and AI executor |
| Across branches | `type: parallel` edges (fan-out) joined by `type: join` into `fan_in_aggregator` | [`fan_out_fan_in.yaml`](fan_out_fan_in.yaml), [`32-parallel-processing`](32-parallel-processing) |
| Per item through several steps | `for_each_content` with `max_concurrent` items | [`batch_subworkflow_example.yaml`](batch_subworkflow_example.yaml), [`28-advanced-batch`](28-advanced-batch) |

Routing variants:

- **Conditional edges** send each item only to the branches whose condition matches it, with an optional
  `default: true` target ([`conditional_routing.yaml`](conditional_routing.yaml),
  [`44-conditional-routing`](44-conditional-routing)).
- **Step conditions** (`settings.condition`) let a step skip non-matching items, which pass through unchanged.
- **Sub-pipelines** package a chain of steps under a name and run it as one step
  ([`article_processing_subworkflow.yaml`](article_processing_subworkflow.yaml), [`19-sub-pipelines`](19-sub-pipelines)).

Rules that keep parallel graphs predictable: give each branch its own output field, join branches with
`fan_in_aggregator`, end the graph in one sink, and run pipelines with a list of items. Details:
[Pipeline authoring — parallel processing](../../docs/06-pipeline-authoring.md#parallel-processing-fan-out-and-fan-in)
and [conditional edges](../../docs/06-pipeline-authoring.md#conditional-edges).
