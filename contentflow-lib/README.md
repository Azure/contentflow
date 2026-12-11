# ContentFlow library

The core Python package: it turns YAML pipeline definitions into Microsoft Agent Framework workflows and runs them
over `Content` items with 37 catalogued executors (extraction, AI analysis, transformation, outputs, control flow,
document sets). The API and worker embed it; you can also run pipelines directly from Python.

> **Full documentation:** [Pipeline authoring](../docs/06-pipeline-authoring.md) ·
> [Executor reference](../docs/07-executor-reference.md) · [Custom executors](../docs/08-custom-executors.md) ·
> [Solution scenarios](../docs/15-solution-scenarios.md) · [Local development](../docs/13-local-development.md)

## Install

```bash
conda create -n contentflow python=3.12 -y && conda activate contentflow
cd contentflow-lib
pip install -e .
python -m pytest -q
```

## Run a pipeline

```python
import asyncio
from pathlib import Path

from contentflow.models import Content, ContentIdentifier
from contentflow.pipeline import PipelineExecutor


def local_item(path: Path) -> Content:
    return Content(id=ContentIdentifier(
        canonical_id=path.name, unique_id=path.name, source_name="local",
        source_type="local_file", path=str(path), filename=path.name))


async def main():
    async with PipelineExecutor.from_config_file(
        config_path="my-pipeline.yaml", pipeline_name="my-pipeline"
    ) as pipeline:
        result = await pipeline.execute([local_item(Path("samples/99-assets/sample.pdf"))])
    print(result.status, result.error)


asyncio.run(main())
```

A complete, verified example with its YAML is in
[Pipeline authoring — Testing pipelines locally](../docs/06-pipeline-authoring.md#testing-pipelines-locally).

## Layout

| Path | Contents |
|---|---|
| `contentflow/pipeline/` | `PipelineFactory`, `PipelineExecutor` |
| `contentflow/executors/` | Executor implementations and base classes (`experimental/` is not supported in deployments) |
| `contentflow/models/` | `Content`, `ContentIdentifier`, results |
| `contentflow/utils/` | Secret resolution and redaction, condition evaluator, configuration provider |
| `executor_catalog.yaml` | The executors the API and UI offer (bump `version` when you change an entry) |
| `samples/` | Runnable samples ([index](samples/README.md)) and sample documents (`99-assets/`) |
