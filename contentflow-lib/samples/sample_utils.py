"""Helpers shared by the sample scripts: local content items, result output and the samples' paths."""

import json
import sys
from pathlib import Path
from typing import Iterable, List

SAMPLES_DIR = Path(__file__).parent
LIB_DIR = SAMPLES_DIR.parent
ASSETS_DIR = SAMPLES_DIR / "99-assets"

# Make `import contentflow` work when the library is not installed (pip install -e contentflow-lib)
if str(LIB_DIR) not in sys.path:
    sys.path.insert(0, str(LIB_DIR))

from contentflow.models import Content, ContentIdentifier  # noqa: E402


def local_item(path: Path, **data) -> Content:
    """A content item for a local file, read by content_retriever (source_type local_file)."""
    path = Path(path)
    return Content(
        id=ContentIdentifier(
            canonical_id=path.name,
            unique_id=path.name,
            source_name="local",
            source_type="local_file",
            path=str(path),
            filename=path.name,
        ),
        data=data,
    )


def local_items(paths: Iterable[Path]) -> List[Content]:
    return [local_item(p) for p in paths]


def save_result(result, sample_dir: Path, name: str) -> Path:
    """Write a PipelineResult to <sample>/output/<name>.json (the output folder is git-ignored)."""
    output_dir = Path(sample_dir) / "output"
    output_dir.mkdir(exist_ok=True)
    output_file = output_dir / f"{name}.json"
    output_file.write_text(result.model_dump_json(indent=2))
    return output_file


def summarize(result) -> str:
    """One line per item: id, status and the data keys it carries."""
    items = result.content if isinstance(result.content, list) else [result.content]
    lines = [f"status={result.status.value} items={len(items)} duration={result.duration_seconds:.1f}s"
             + (f" error={result.error}" if result.error else "")]
    for item in items:
        if isinstance(item, Content):
            lines.append(f"  {item.id.canonical_id}: {item.get_status()} data={sorted(item.data)[:8]}")
    return "\n".join(lines)


def dump(value) -> str:
    return json.dumps(value, indent=2, default=str)
