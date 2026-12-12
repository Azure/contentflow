"""
Build a knowledge graph from the PDFs in 99-assets (needs Azure OpenAI).

    export AZURE_OPENAI_ENDPOINT=https://<ai-services>.openai.azure.com/   # or set it in samples/.env
    az login
    python build_knowledge_graph.py

Writes output/knowledge_graph.json (merged nodes and edges) and output/knowledge_graph_result.json.
"""

import asyncio
import json
import os
import sys
from pathlib import Path

from dotenv import load_dotenv

sys.path.insert(0, str(Path(__file__).parent.parent))

from sample_utils import ASSETS_DIR, SAMPLES_DIR, local_items, save_result  # noqa: E402

from contentflow.pipeline import PipelineExecutor  # noqa: E402

SAMPLE_DIR = Path(__file__).parent
load_dotenv(SAMPLES_DIR / ".env")


def merge_graphs(items) -> dict:
    """Merge per-document graphs; nodes with the same id are merged, edges are de-duplicated."""
    nodes, edges = {}, {}
    for item in items:
        graph = item.data.get("graph")
        if not isinstance(graph, dict):
            continue
        for node in graph.get("nodes", []):
            merged = nodes.setdefault(node["id"], {**node, "properties": {}, "sources": []})
            merged["properties"].update(node.get("properties") or {})
            merged["sources"].append(item.id.filename)
        for edge in graph.get("edges", []):
            key = (edge.get("source"), edge.get("type"), edge.get("target"))
            edges.setdefault(key, {**edge, "sources": []})["sources"].append(item.id.filename)
    return {"nodes": list(nodes.values()), "edges": list(edges.values())}


async def main() -> bool:
    if not os.getenv("AZURE_OPENAI_ENDPOINT"):
        print("Set AZURE_OPENAI_ENDPOINT (environment or samples/.env) and run `az login` first.")
        return False
    async with PipelineExecutor.from_config_file(SAMPLE_DIR / "knowledge_graph_build.yaml") as pipeline:
        result = await pipeline.execute(local_items(sorted(ASSETS_DIR.glob("*.pdf"))))

    print(f"Status: {result.status.value} {result.error or ''}")
    graph = merge_graphs(result.content)
    output_dir = SAMPLE_DIR / "output"
    output_dir.mkdir(exist_ok=True)
    (output_dir / "knowledge_graph.json").write_text(json.dumps(graph, indent=2))
    print(f"Graph: {len(graph['nodes'])} nodes, {len(graph['edges'])} edges -> {output_dir / 'knowledge_graph.json'}")
    print(f"Run result: {save_result(result, SAMPLE_DIR, 'knowledge_graph_result')}")
    return result.status.value == "completed"


if __name__ == "__main__":
    sys.exit(0 if asyncio.run(main()) else 1)
