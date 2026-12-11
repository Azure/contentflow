"""
Pipeline definition handling for vault processing.

Mirrors the API's execution contract (``contentflow-api/app/services/pipeline_definition.py``) so a
vault runs the same definition an API execution would:

- the revision that may run is the approved snapshot (``approved_yaml``) when
  ``PIPELINE_APPROVAL_REQUIRED`` is true, otherwise the current ``yaml``; disabled pipelines never run;
- ``${execution.id}`` and ``${execution.pipeline_id}`` are filled in at run time;
- ``${inputs.<name>}`` parameters cannot be supplied to vault runs, so a pipeline that declares them is
  rejected with a clear error.
"""
import copy
import re
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional

import yaml

PARAMETER_PLACEHOLDER = re.compile(r"\$\{inputs\.([A-Za-z_][A-Za-z0-9_]{0,63})\}")
EXECUTION_PLACEHOLDER = re.compile(r"\$\{execution\.(id|pipeline_id)\}")

SKIP_DISABLED = "pipeline_disabled"
SKIP_NOT_APPROVED = "no_approved_revision"
SKIP_PARAMETERS = "declares_input_parameters"
SKIP_INVALID = "invalid_definition"
SKIP_NO_INPUT = "no_input_executor"


class PipelineNotRunnableError(Exception):
    """The pipeline cannot be run by the worker (disabled, unapproved, parameterised or invalid)."""

    def __init__(self, reason: str, message: str):
        super().__init__(message)
        self.reason = reason
        self.message = message


@dataclass
class RunnableDefinition:
    """The pipeline definition the worker may run, with the revision it came from.

    ``document`` is the whole parsed YAML (other ``pipelines:`` entries can be sub-pipelines);
    ``definition`` is a copy of its main pipeline.
    """
    pipeline_id: str
    pipeline_name: str
    revision: Optional[int]
    definition: Dict[str, Any]
    document: Dict[str, Any]


def _iter_strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for item in value.values():
            yield from _iter_strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from _iter_strings(item)


def declared_parameters(definition: Any) -> set[str]:
    """Parameter names referenced as ``${inputs.<name>}`` in the definition."""
    names: set[str] = set()
    for text in _iter_strings(definition):
        names.update(PARAMETER_PLACEHOLDER.findall(text))
    return names


def get_pipeline_definition(document: dict, name: Optional[str] = None) -> dict:
    """The definition from ``pipeline:``, a ``pipelines:`` list (matched by name) or the document root."""
    pipelines = document.get("pipelines")
    if isinstance(pipelines, list) and pipelines:
        for definition in pipelines:
            if isinstance(definition, dict) and name and definition.get("name") == name:
                return definition
        if len(pipelines) == 1:
            return pipelines[0]
        raise PipelineNotRunnableError(SKIP_INVALID, f"Pipeline '{name}' not found in the pipelines list")
    return document.get("pipeline", document)


def parse_document(yaml_text: Optional[str], name: Optional[str] = None) -> tuple[dict, dict]:
    """Parse stored pipeline YAML; return the document and a copy of its main pipeline definition."""
    try:
        document = yaml.safe_load(yaml_text or "")
    except yaml.YAMLError as e:
        raise PipelineNotRunnableError(SKIP_INVALID, f"Pipeline YAML is not valid YAML: {e}") from e
    if not isinstance(document, dict):
        raise PipelineNotRunnableError(SKIP_INVALID, "Pipeline YAML must be a mapping")
    definition = get_pipeline_definition(document, name)
    if not isinstance(definition, dict) or not isinstance(definition.get("executors"), list) or not definition["executors"]:
        raise PipelineNotRunnableError(SKIP_INVALID, "Pipeline YAML must define pipeline.executors")
    definition = copy.deepcopy(definition)
    if not definition.get("name") and name:
        definition["name"] = name
    return document, definition


def parse_definition(yaml_text: Optional[str], name: Optional[str] = None) -> dict:
    """Parse stored pipeline YAML and return a copy of the main pipeline definition."""
    return parse_document(yaml_text, name)[1]


def select_runnable_definition(pipeline: Dict[str, Any], approval_required: bool) -> RunnableDefinition:
    """
    Return the definition the worker may run for a pipeline document.

    Raises:
        PipelineNotRunnableError: the pipeline is disabled, has no approved revision (when approval is
            required), declares ``${inputs.*}`` parameters, or its YAML is invalid.
    """
    pipeline_id = pipeline.get("id")
    name = pipeline.get("name") or pipeline_id
    if pipeline.get("enabled") is False:
        raise PipelineNotRunnableError(
            SKIP_DISABLED,
            f"Pipeline '{name}' is disabled. Enable the pipeline to resume vault processing.",
        )

    if approval_required:
        yaml_text, revision = pipeline.get("approved_yaml"), pipeline.get("approved_revision")
        if not yaml_text or not revision:
            raise PipelineNotRunnableError(
                SKIP_NOT_APPROVED,
                f"Pipeline '{name}' has no approved revision. An approver must approve a revision "
                "before the vault can process content (PIPELINE_APPROVAL_REQUIRED=true).",
            )
    else:
        yaml_text, revision = pipeline.get("yaml"), pipeline.get("revision")

    document, definition = parse_document(yaml_text, name)

    # Sub-pipelines in the same document can't receive parameters either
    parameters = declared_parameters(document)
    if parameters:
        placeholders = ", ".join("${inputs.%s}" % p for p in sorted(parameters))
        raise PipelineNotRunnableError(
            SKIP_PARAMETERS,
            f"Pipeline '{name}' (revision {revision}) declares input parameters ({placeholders}). Vault "
            "processing cannot supply parameters; remove the placeholders or run the pipeline through the API.",
        )

    return RunnableDefinition(pipeline_id=pipeline_id, pipeline_name=definition.get("name") or name,
                              revision=revision, definition=definition, document=document)


def build_run_document(runnable: RunnableDefinition, definition: Dict[str, Any]) -> Dict[str, Any]:
    """A copy of the runnable document whose main pipeline is replaced by ``definition``."""
    document = copy.deepcopy(runnable.document)
    main = get_pipeline_definition(document, runnable.pipeline_name)
    if main is document:
        return copy.deepcopy(definition)
    if document.get("pipeline") is main:
        document["pipeline"] = copy.deepcopy(definition)
    else:
        pipelines = document["pipelines"]
        index = next(i for i, p in enumerate(pipelines) if p is main)
        pipelines[index] = copy.deepcopy(definition)
    return document


def apply_execution_values(definition: Any, execution_id: str, pipeline_id: str) -> Any:
    """Return a copy of the definition with ``${execution.id}`` and ``${execution.pipeline_id}`` filled."""
    values = {"id": execution_id, "pipeline_id": pipeline_id}

    def _fill(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: _fill(v) for k, v in value.items()}
        if isinstance(value, list):
            return [_fill(v) for v in value]
        if isinstance(value, str):
            return EXECUTION_PLACEHOLDER.sub(lambda m: values[m.group(1)], value)
        return value

    return _fill(copy.deepcopy(definition))


def exclude_executor(definition: dict, executor_id: str) -> dict:
    """
    Remove an executor (the already-run input executor) from a definition.

    Raises:
        PipelineNotRunnableError: the executor is not part of the definition, for example because the
            revision changed after the content was discovered.
    """
    definition = copy.deepcopy(definition)
    executors = definition.get("executors") or []
    if not any(isinstance(e, dict) and e.get("id") == executor_id for e in executors):
        raise PipelineNotRunnableError(
            SKIP_INVALID,
            f"Input executor '{executor_id}' that discovered this content is not part of the pipeline revision "
            "that may run. The pipeline changed after discovery; the next crawl queues content for the new revision.",
        )
    definition["executors"] = [e for e in executors if not (isinstance(e, dict) and e.get("id") == executor_id)]

    if isinstance(definition.get("execution_sequence"), list):
        definition["execution_sequence"] = [s for s in definition["execution_sequence"] if s != executor_id]

    if isinstance(definition.get("edges"), list):
        edges = []
        for edge in definition["edges"]:
            edge = _edge_without(edge, executor_id)
            if edge is not None:
                edges.append(edge)
        definition["edges"] = edges
    return definition


def _edge_without(edge: Any, executor_id: str) -> Optional[Any]:
    """The edge with ``executor_id`` removed from its ends, or None when nothing remains."""
    if not isinstance(edge, dict):
        return edge
    edge = dict(edge)
    for end in ("from", "to"):
        value = edge.get(end)
        if value == executor_id:
            return None
        if isinstance(value, list):
            kept = [v for v in value if v != executor_id and not (isinstance(v, dict) and v.get("target") == executor_id)]
            if not kept:
                return None
            edge[end] = kept
    return edge
