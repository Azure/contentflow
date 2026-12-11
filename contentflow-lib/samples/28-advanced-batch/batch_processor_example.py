"""
Advanced batch processing, run locally on 10-table-row-splitter/sample_data.csv.

    python batch_processor_example.py

Writes output/advanced_batch_result.json (git-ignored).
"""

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from sample_utils import SAMPLES_DIR, dump, local_items, save_result  # noqa: E402

from contentflow.pipeline import PipelineExecutor  # noqa: E402

SAMPLE_DIR = Path(__file__).parent


async def main() -> bool:
    csv_file = SAMPLES_DIR / "10-table-row-splitter" / "sample_data.csv"
    async with PipelineExecutor.from_config_file(SAMPLE_DIR / "batch_processor_config.yaml") as pipeline:
        result = await pipeline.execute(local_items([csv_file]))

    print(f"Status: {result.status.value} {result.error or ''}")
    merged = result.content[0] if isinstance(result.content, list) else result.content
    documents = merged.data["records"]["documents"]
    print(f"Records: {len(documents)}")
    for doc in documents:
        print(f"  {doc['data']['employee']['name']:<16} review={doc['data'].get('review', {})}")
    print("Salary totals:", dump(merged.data["field_aggregations"]["aggregations"]["salary"]))
    print(f"Output: {save_result(result, SAMPLE_DIR, 'advanced_batch_result')}")
    return result.status.value == "completed"


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
