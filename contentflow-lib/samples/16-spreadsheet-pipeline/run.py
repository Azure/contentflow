"""
Split the "Sales Overview" sheet of 99-assets/retail_store_data.xlsx into one record per row (local).

    python run.py

Writes output/spreadsheet_result.json (git-ignored).
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from sample_utils import ASSETS_DIR, local_items, save_result  # noqa: E402

from contentflow.pipeline import PipelineExecutor  # noqa: E402

SAMPLE_DIR = Path(__file__).parent


async def main() -> bool:
    async with PipelineExecutor.from_config_file(SAMPLE_DIR / "pipeline-config.yaml") as pipeline:
        result = await pipeline.execute(local_items([ASSETS_DIR / "retail_store_data.xlsx"]))

    print(f"Status: {result.status.value} {result.error or ''}")
    for row in result.content:
        print(f"  {row.id.canonical_id}: {row.data}")
    print(f"Output: {save_result(result, SAMPLE_DIR, 'spreadsheet_result')}")
    return result.status.value == "completed"


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
