"""
Parallel AI analysis of 99-assets/sample.pdf (needs Azure OpenAI).

    export AZURE_OPENAI_ENDPOINT=https://<ai-services>.openai.azure.com/   # or set it in samples/.env
    az login
    python parallel_example.py

Writes output/parallel_result.json (git-ignored).
"""

import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).parent.parent))

from sample_utils import ASSETS_DIR, SAMPLES_DIR, dump, local_items, save_result  # noqa: E402

from contentflow.pipeline import PipelineExecutor  # noqa: E402

SAMPLE_DIR = Path(__file__).parent
load_dotenv(SAMPLES_DIR / ".env")


async def main() -> bool:
    if not os.getenv("AZURE_OPENAI_ENDPOINT"):
        print("Set AZURE_OPENAI_ENDPOINT (environment or samples/.env) and run `az login` first.")
        return False
    async with PipelineExecutor.from_config_file(SAMPLE_DIR / "parallel_config.yaml") as pipeline:
        result = await pipeline.execute(local_items([ASSETS_DIR / "sample.pdf"]))

    print(f"Status: {result.status.value} {result.error or ''}")
    item = result.content[0]
    for field in ("summary", "entities", "keywords", "language"):
        print(f"{field}: {dump(item.data.get(field))[:400]}")
    print("Failed branches:", [log.executor_id for log in item.executor_logs if log.status == "failed"])
    print(f"Output: {save_result(result, SAMPLE_DIR, 'parallel_result')}")
    return result.status.value == "completed"


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
