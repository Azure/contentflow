"""
Page-level processing with a sub-pipeline, run locally on 99-assets/sample.pdf.

    python subpipeline_example.py

Writes output/page_processing_result.json (git-ignored).
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from sample_utils import ASSETS_DIR, local_items, save_result  # noqa: E402

from contentflow.pipeline import PipelineExecutor  # noqa: E402

SAMPLE_DIR = Path(__file__).parent


async def main() -> bool:
    # No pipeline_name: the file's root pipeline (page_processing) is selected
    async with PipelineExecutor.from_config_file(SAMPLE_DIR / "subpipeline_config.yaml") as pipeline:
        print(f"Running pipeline: {pipeline.pipeline_name}")
        result = await pipeline.execute(local_items([ASSETS_DIR / "sample.pdf"]))

    print(f"Status: {result.status.value} {result.error or ''}")
    for page in result.content:
        print(f"  {page.id.canonical_id}: page {page.data.get('page_number')}, "
              f"{len(page.data.get('text') or '')} chars, {len(page.data.get('chunks', []))} chunk(s)")
    print(f"Output: {save_result(result, SAMPLE_DIR, 'page_processing_result')}")
    return result.status.value == "completed"


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
