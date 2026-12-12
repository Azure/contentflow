"""
Run the nested sub-pipeline sample locally on the PDFs in 99-assets.

    python run.py

Writes output/nested_subpipeline_result.json (git-ignored).
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from sample_utils import ASSETS_DIR, local_items, save_result, summarize  # noqa: E402

from contentflow.pipeline import PipelineExecutor  # noqa: E402

SAMPLE_DIR = Path(__file__).parent


async def main() -> bool:
    documents = local_items(sorted(ASSETS_DIR.glob("*.pdf")))
    async with PipelineExecutor.from_config_file(SAMPLE_DIR / "nested_subpipelines.yaml") as pipeline:
        result = await pipeline.execute(documents)

    print(summarize(result))
    for item in result.content:
        print(f"  {item.id.filename}: {len(item.data.get('chunks', []))} chunks; steps: "
              f"{[log.executor_id for log in item.executor_logs]}")
    # The step after a sub-pipeline runs once per batch
    print("  'done' ran", sum(1 for e in result.events if e.event_type == "executor_invoked" and e.executor_id == "done"),
          "time(s)")
    print(f"Output: {save_result(result, SAMPLE_DIR, 'nested_subpipeline_result')}")
    return result.status.value == "completed"


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
