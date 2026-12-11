"""
Run the pattern pipelines in this folder locally (no Azure services needed).

    python run_patterns.py                 # all patterns
    python run_patterns.py conditional_routing

Results are written to samples/output/<pattern>.json (git-ignored).
"""

import asyncio
import sys

from sample_utils import ASSETS_DIR, SAMPLES_DIR, local_items, save_result, summarize

from contentflow.pipeline import PipelineExecutor

PDFS = [ASSETS_DIR / "sample.pdf", ASSETS_DIR / "Artificial-Intelligence.pdf"]
PATTERNS = {
    "fan_out_fan_in": ("fan_out_fan_in.yaml", PDFS[:1]),
    "split_merge": ("split_merge.yaml", [SAMPLES_DIR / "10-table-row-splitter" / "sample_data.csv"]),
    "conditional_routing": ("conditional_routing.yaml", [ASSETS_DIR / "sample.pdf", ASSETS_DIR / "sample.xlsx",
                                                         SAMPLES_DIR / "10-table-row-splitter" / "sample_data.csv"]),
    "article_processing": ("article_processing_subworkflow.yaml", PDFS),
    "batch_processing": ("batch_subworkflow_example.yaml", PDFS),
}


async def run(name: str) -> bool:
    config, files = PATTERNS[name]
    async with PipelineExecutor.from_config_file(SAMPLES_DIR / config) as pipeline:
        result = await pipeline.execute(local_items(files))
    print(f"== {name}: {summarize(result)}")
    print(f"   output: {save_result(result, SAMPLES_DIR, name)}")
    return result.status.value == "completed"


async def main(names):
    results = [await run(name) for name in names]
    return all(results)


if __name__ == "__main__":
    selected = sys.argv[1:] or list(PATTERNS)
    sys.exit(0 if asyncio.run(main(selected)) else 1)
