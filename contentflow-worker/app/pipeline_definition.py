"""
Pipeline definition handling for vault processing.

Mirrors the API's execution contract (``contentflow-api/app/services/pipeline_definition.py``) so a
vault runs the same definition an API execution would:

- the revision that may run is the approved snapshot (``approved_yaml``) when
  ``PIPELINE_APPROVAL_REQUIRED`` is true, otherwise the current ``yaml``; disabled pipelines never run;
- ``${execution.id}`` and ``${execution.pipeline_id}`` are filled in at run time;
- ``${inputs.<name>}`` parameters cannot be supplied to vault runs, so a pipeline that declares them is
  rejected with a clear error;
- ``subpipeline`` steps that reference a saved pipeline (``settings.pipeline_id``) are resolved with the
  same rules (exists, enabled, approved revision, no parameters, parent's ``${execution.*}`` values,
  at most MAX_SUBPIPELINE_DEPTH levels, no cycles) before the run, and handed to the library through a
  ``pipeline_resolver`` as a definition named ``saved_<pipeline_id>``.
"""
import copy
import re
from dataclasses import dataclass
from typing import Any, Callable, Dict, Iterable, List, Optional, Tuple

import yaml

PARAMETER_PLACEHOLDER = re.compile(r"\$\{inputs\.([A-Za-z_][A-Za-z0-9_]{0,63})\}")
EXECUTION_PLACEHOLDER = re.compile(r"\$\{execution\.(id|pipeline_id)\}")

SKIP_DISABLED = "pipeline_disabled"
SKIP_NOT_APPROVED = "no_approved_revision"
SKIP_PARAMETERS = "declares_input_parameters"
SKIP_INVALID = "invalid_definition"
SKIP_NO_INPUT = "no_input_executor"
SKIP_SUBPIPELINE = "subpipeline_not_runnable"

SUBPIPELINE_TYPES = {"subpipeline", "sub-pipeline", "sub_pipeline"}
NESTED_PIPELINES_KEY = "subpipelines"
MAX_SUBPIPELINE_DEPTH = 5


class PipelineNotRunnableError(Exception):
    """The pipeline cannot be run by the worker (disabled, unapproved, parameterised or invalid)."""

    def __init__(self, reason: str, message: str, detail: Optional[str] = None):
        super().__init__(message)
        self.reason = reason
        self.message = message
        # Identifies the condition beyond the reason (for example the sub-pipeline concerned)
        self.detail = detail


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


def select_runnable_definition(pipeline: Dict[str, Any], approval_required: bool,
                               check_parameters: bool = True) -> RunnableDefinition:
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
    parameters = declared_parameters(document) if check_parameters else set()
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


# region saved sub-pipelines


@dataclass
class ResolvedSubpipeline:
    """A saved pipeline referenced by a ``subpipeline`` step, resolved for one run."""
    pipeline_id: str
    name: str
    revision: Optional[int]
    definition: Dict[str, Any]


def saved_pipeline_name(pipeline_id: str) -> str:
    """The unique name a resolved saved pipeline gets in the run (Contract 10)."""
    return f"saved_{pipeline_id}"


MAX_PIPELINE_ID_LENGTH = 255


def _is_disabled(settings: Any) -> bool:
    enabled = (settings or {}).get("enabled", True) if isinstance(settings, dict) else True
    if isinstance(enabled, str):
        return enabled.strip().lower() in ("false", "0", "no", "off")
    return enabled is False


def _subpipeline_steps(value: Any) -> List[Dict[str, Any]]:
    """Every enabled ``subpipeline`` step anywhere in a document (main, sibling, nested and inline pipelines
    and inner steps). Disabled steps and inline definitions next to a ``pipeline_id`` never run, so they're
    not searched."""
    steps: List[Dict[str, Any]] = []

    def walk(node: Any):
        if isinstance(node, list):
            for item in node:
                walk(item)
        elif isinstance(node, dict):
            settings = node.get("settings")
            if str(node.get("type", "")).strip() in SUBPIPELINE_TYPES and isinstance(settings, dict):
                if _is_disabled(settings):
                    return
                steps.append(node)
                if settings.get("pipeline_id") not in (None, ""):
                    return  # the reference is authoritative
            for item in node.values():
                walk(item)

    walk(value)
    return steps


def subpipeline_references(value: Any) -> List[Tuple[str, Any]]:
    """``(step_id, pipeline_id)`` of every enabled ``subpipeline`` step that references a saved pipeline."""
    return [(str(step.get("id") or "?"), step["settings"]["pipeline_id"])
            for step in _subpipeline_steps(value)
            if step["settings"].get("pipeline_id") not in (None, "")]


def undefined_named_subpipelines(definition: Any) -> List[str]:
    """Sub-pipelines a definition uses by name (``settings.pipeline``) without defining them itself, either
    inline or under ``subpipelines:``."""
    defined: set[str] = set()

    def collect(node: Any):
        if isinstance(node, dict):
            for nested in node.get(NESTED_PIPELINES_KEY) or []:
                if isinstance(nested, dict) and isinstance(nested.get("name"), str):
                    defined.add(nested["name"])
            for item in node.values():
                collect(item)
        elif isinstance(node, list):
            for item in node:
                collect(item)

    collect(definition)
    used = {step["settings"]["pipeline"] for step in _subpipeline_steps(definition)
            if step["settings"].get("pipeline_id") in (None, "") and isinstance(step["settings"].get("pipeline"), str)}
    return sorted(used - defined)


def _literal_pipeline_id(step_id: str, pipeline_id: Any) -> str:
    if (not isinstance(pipeline_id, str) or not pipeline_id.strip() or len(pipeline_id) > MAX_PIPELINE_ID_LENGTH
            or "${" in pipeline_id or any(ord(ch) < 32 for ch in pipeline_id)):
        raise PipelineNotRunnableError(
            SKIP_SUBPIPELINE,
            f"Sub-pipeline step '{step_id}': settings.pipeline_id must be the literal id of a saved pipeline "
            f"(got {str(pipeline_id)[:80]!r}).",
            detail=f"{step_id}: invalid pipeline_id",
        )
    return pipeline_id.strip()


def resolve_subpipelines(
    document: Dict[str, Any],
    load_pipeline: Callable[[str], Optional[Dict[str, Any]]],
    approval_required: bool,
    execution_id: str,
    parent_pipeline_id: str,
    max_depth: int = MAX_SUBPIPELINE_DEPTH,
) -> Dict[str, ResolvedSubpipeline]:
    """
    Resolve every saved pipeline a document references, recursively, before the run (the same rules as
    the API).

    Args:
        document: The (parent) pipeline document that will run, before ``${execution.*}`` is filled
        load_pipeline: Returns a pipeline document by id, or None if it doesn't exist
        approval_required: PIPELINE_APPROVAL_REQUIRED
        execution_id / parent_pipeline_id: values for ``${execution.*}`` in referenced pipelines

    Raises:
        PipelineNotRunnableError (SKIP_SUBPIPELINE): a ``pipeline_id`` isn't a literal id, or a referenced
            pipeline is missing, disabled, unapproved, invalid, declares ``${inputs.*}``, uses sub-pipelines by
            name that it doesn't define, is nested too deeply or is part of a cycle
    """
    loaded: Dict[str, Optional[Dict[str, Any]]] = {}
    selected: Dict[str, RunnableDefinition] = {}

    def fail(step_id: str, chain: Tuple[str, ...], pipeline_id: str, problem: str, detail: str):
        via = f" (via {' -> '.join(chain[1:])})" if len(chain) > 1 else ""
        raise PipelineNotRunnableError(
            SKIP_SUBPIPELINE,
            f"Sub-pipeline step '{step_id}'{via} references saved pipeline '{pipeline_id}', which {problem}",
            detail=f"{pipeline_id}: {detail}",
        )

    def select(step_id: str, chain: Tuple[str, ...], pipeline_id: str) -> RunnableDefinition:
        if pipeline_id in selected:
            return selected[pipeline_id]
        if pipeline_id not in loaded:
            loaded[pipeline_id] = load_pipeline(pipeline_id)
        pipeline = loaded[pipeline_id]
        if pipeline is None:
            fail(step_id, chain, pipeline_id, "doesn't exist.", "missing")
        state = f"revision {pipeline.get('revision')}, updated {pipeline.get('updated_at')}"
        try:
            runnable = select_runnable_definition(pipeline, approval_required, check_parameters=False)
        except PipelineNotRunnableError as e:
            fail(step_id, chain, pipeline_id, f"can't run: {e.message}", f"{e.reason} ({state})")
        # Only the selected definition is used, so only it may not declare parameters or use undefined names
        parameters = declared_parameters(runnable.definition)
        if parameters:
            placeholders = ", ".join("${inputs.%s}" % p for p in sorted(parameters))
            fail(step_id, chain, pipeline_id,
                 f"declares input parameters ({placeholders}); referenced pipelines can't receive parameters.",
                 f"{SKIP_PARAMETERS} ({state})")
        undefined = undefined_named_subpipelines(runnable.definition)
        if undefined:
            fail(step_id, chain, pipeline_id,
                 f"uses sub-pipelines it doesn't define ({', '.join(undefined)}); a referenced pipeline must define "
                 "its sub-pipelines inline or under 'subpipelines:', or reference saved pipelines by pipeline_id.",
                 f"undefined sub-pipelines ({state})")
        selected[pipeline_id] = runnable
        return runnable

    def visit(node: Any, chain: Tuple[str, ...]):
        for step_id, raw_id in subpipeline_references(node):
            pipeline_id = _literal_pipeline_id(step_id, raw_id)
            if pipeline_id in chain:
                cycle = " -> ".join(chain[chain.index(pipeline_id):] + (pipeline_id,))
                fail(step_id, chain, pipeline_id, f"creates a reference cycle ({cycle}).", "cycle")
            if len(chain) > max_depth:
                fail(step_id, chain, pipeline_id,
                     f"is nested more than {max_depth} levels deep.", "too deep")
            visit(select(step_id, chain, pipeline_id).definition, chain + (pipeline_id,))

    visit(document, (parent_pipeline_id,))

    resolved: Dict[str, ResolvedSubpipeline] = {}
    for pipeline_id, runnable in selected.items():
        definition = apply_execution_values(runnable.definition, execution_id, parent_pipeline_id)
        definition["name"] = saved_pipeline_name(pipeline_id)
        resolved[pipeline_id] = ResolvedSubpipeline(
            pipeline_id=pipeline_id,
            name=runnable.pipeline_name,
            revision=runnable.revision,
            definition=definition,
        )
    return resolved


def make_pipeline_resolver(resolved: Dict[str, ResolvedSubpipeline]) -> Callable[[Dict[str, Any]], Optional[Dict[str, Any]]]:
    """A library ``pipeline_resolver`` that serves only the pre-resolved saved pipelines (no I/O at run time)."""

    def resolver(settings: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        pipeline_id = (settings or {}).get("pipeline_id")
        if pipeline_id in (None, ""):
            return None
        item = resolved.get(pipeline_id.strip() if isinstance(pipeline_id, str) else pipeline_id)
        if item is None:
            raise PipelineNotRunnableError(
                SKIP_SUBPIPELINE, f"Saved pipeline '{pipeline_id}' wasn't resolved before the run"
            )
        return copy.deepcopy(item.definition)

    return resolver


# endregion
