"""
Route the PDFs in 99-assets by document type with conditional edges (needs Azure OpenAI).

    export AZURE_OPENAI_ENDPOINT=https://<ai-services>.openai.azure.com/   # or set it in samples/.env
    az login
    python conditional_example.py

Without Azure, run the file-type variant instead:  cd .. && python run_patterns.py conditional_routing
Writes output/conditional_routing_result.json (git-ignored).
"""

import asyncio
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).parent.parent))

from sample_utils import ASSETS_DIR, SAMPLES_DIR, local_items, save_result  # noqa: E402

from contentflow.pipeline import PipelineExecutor  # noqa: E402

SAMPLE_DIR = Path(__file__).parent
load_dotenv(SAMPLES_DIR / ".env")


async def main() -> bool:
    if not os.getenv("AZURE_OPENAI_ENDPOINT"):
        print("Set AZURE_OPENAI_ENDPOINT (environment or samples/.env) and run `az login` first.")
        return False
    async with PipelineExecutor.from_config_file(SAMPLE_DIR / "conditional_config.yaml") as pipeline:
        result = await pipeline.execute(local_items(sorted(ASSETS_DIR.glob("*.pdf"))))

    print(f"Status: {result.status.value} {result.error or ''}")
    for item in result.content:
        branch = next((log.executor_id for log in item.executor_logs
                       if log.executor_id in ("invoice_fields", "contract_review", "summary_only")), None)
        print(f"  {item.id.filename}: {item.data.get('classification')} -> {branch}")
    print(f"Output: {save_result(result, SAMPLE_DIR, 'conditional_routing_result')}")
    return result.status.value == "completed"


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
