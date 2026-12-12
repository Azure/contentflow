"""
Pipeline definition handling: parsing, secret policy, redaction and the execution request contract.

Execution request contract (``POST /api/pipelines/{id}/execute``)::

    {
      "inputs": {
        "content":    [ {"id": {"source_type": "azure_blob", "container": "...", "path": "..."},
                         "data": {...}} ],
        "parameters": { "<name>": <string | number | boolean> }
      }
    }

- ``content`` items are passed to the workflow as its input. Only allowlisted source types and
  containers are accepted, blob paths are normalised, ``azure_blob`` items always target this
  deployment's storage account (``source_name`` is set to ``BLOB_STORAGE_ACCOUNT_NAME``; another
  account is rejected), and ``data`` keys that look like file paths or URLs are rejected so a caller
  cannot redirect an executor to arbitrary local files, hosts or storage accounts.
- ``parameters`` fill ``${inputs.<name>}`` placeholders in the pipeline definition. A pipeline
  declares its parameters simply by referencing them; undeclared or missing parameters are rejected
  and values cannot contain ``${`` references.
- ``${execution.id}`` and ``${execution.pipeline_id}`` are replaced at run time so output
  locations can be scoped to the execution.

What an execution runs (the *runnable*): the pipeline selected from the stored document by name and,
when the document has a ``pipelines:`` list, the document's other pipelines as siblings that
``subpipeline`` steps can use by name (``{"pipeline": selected, "pipelines": siblings}``).
``subpipeline`` steps can also reference a saved pipeline with ``settings.pipeline_id``. These
references are resolved when the execution is accepted, under the same governance as the executed
pipeline, and the resolved revisions are frozen on the execution record (see
``resolve_saved_pipeline_references``).
"""

import copy
import hashlib
import json
import os
import posixpath
import re
from typing import Any, Awaitable, Callable, Iterable, Optional

import yaml

from contentflow.utils.secrets import find_literal_secrets, redact_secrets


class PipelineDefinitionError(ValueError):
    """The pipeline definition is invalid or violates the secret policy."""


class ExecutionRequestError(ValueError):
    """The execution request does not satisfy the pipeline's input contract."""


PARAMETER_PLACEHOLDER = re.compile(r"\$\{inputs\.([A-Za-z_][A-Za-z0-9_]{0,63})\}")
EXECUTION_PLACEHOLDER = re.compile(r"\$\{execution\.(id|pipeline_id)\}")
ENV_REFERENCE = re.compile(r"^\$\{([A-Za-z_][A-Za-z0-9_]*)\}$")
_PATH_LIKE_TOKENS = {"path", "paths", "file", "files", "filepath", "dir", "directory", "url", "uri", "location"}
_IDENTIFIER_KEYS = {"canonical_id", "unique_id", "source_name", "source_type", "container", "path", "filename", "metadata"}
MAX_PARAMETER_LENGTH = 1024
MAX_PATH_LENGTH = 1024
SUBPIPELINE_TYPES = frozenset({"subpipeline", "sub-pipeline", "sub_pipeline"})
NESTED_PIPELINES_KEY = "subpipelines"
SAVED_PIPELINE_NAME_PREFIX = "saved_"
MAX_SUBPIPELINE_DEPTH = 5
MAX_PIPELINE_ID_LENGTH = 255


def sha256_text(text: str) -> str:
    return hashlib.sha256((text or "").encode("utf-8")).hexdigest()


def sha256_json(value: Any) -> str:
    return sha256_text(json.dumps(value, sort_keys=True, separators=(",", ":"), default=str))


def parse_pipeline_yaml(text: str) -> dict:
    """Parse a stored pipeline YAML document."""
    try:
        data = yaml.safe_load(text or "")
    except yaml.YAMLError as e:
        raise PipelineDefinitionError("Pipeline YAML is not valid YAML") from e
    if not isinstance(data, dict):
        raise PipelineDefinitionError("Pipeline YAML must be a mapping")
    definitions = data["pipelines"] if isinstance(data.get("pipelines"), list) else [get_pipeline_definition(data)]
    for definition in definitions:
        if not isinstance(definition, dict) or not isinstance(definition.get("executors"), list) or not definition["executors"]:
            raise PipelineDefinitionError("Pipeline YAML must define pipeline.executors")
    return data


def get_pipeline_definition(data: dict, name: str | None = None) -> dict:
    """The pipeline definition from ``pipeline:``, a ``pipelines:`` list (matched by name) or the document root."""
    pipelines = data.get("pipelines")
    if isinstance(pipelines, list) and pipelines:
        for definition in pipelines:
            if isinstance(definition, dict) and name and definition.get("name") == name:
                return definition
        if len(pipelines) == 1:
            return pipelines[0]
        raise PipelineDefinitionError(f"Pipeline '{name}' not found in the pipelines list")
    return data.get("pipeline", data)


def runnable_yaml(pipeline: Any, approval_required: bool) -> tuple[Optional[str], Optional[int]]:
    """The (YAML, revision) an execution would run: the approved revision when approval is required,
    otherwise the current revision. Returns (None, None) when no approved revision exists."""
    if approval_required:
        if not pipeline.approved_yaml or not pipeline.approved_revision:
            return None, None
        return pipeline.approved_yaml, pipeline.approved_revision
    return pipeline.yaml, pipeline.revision


def build_runnable(document: dict, name: Optional[str] = None) -> dict:
    """The definition an execution runs, as a copy.

    The selected pipeline alone, or ``{"pipeline": selected, "pipelines": siblings}`` when the document
    defines other pipelines, so ``subpipeline`` steps can use them by name.
    """
    selected = get_pipeline_definition(document, name)
    candidates = []
    if isinstance(document.get("pipeline"), dict):
        candidates.append(document["pipeline"])
    if isinstance(document.get("pipelines"), list):
        candidates.extend(document["pipelines"])
    siblings = [copy.deepcopy(d) for d in candidates if isinstance(d, dict) and d is not selected]
    selected = copy.deepcopy(selected)
    if name and not selected.get("name"):
        selected["name"] = name
    return {"pipeline": selected, "pipelines": siblings} if siblings else selected


def runnable_definition(yaml_text: str, name: Optional[str] = None) -> dict:
    """Parse stored pipeline YAML and return its runnable (see ``build_runnable``)."""
    return build_runnable(parse_pipeline_yaml(yaml_text), name)


def runnable_parameters(pipeline: Any, approval_required: bool) -> list[str]:
    """Sorted ``${inputs.<name>}`` parameters of the runnable of the revision an execution would run."""
    yaml_text, _ = runnable_yaml(pipeline, approval_required)
    if not yaml_text:
        return []
    try:
        runnable = runnable_definition(yaml_text, pipeline.name)
    except PipelineDefinitionError:
        return []
    return sorted(declared_parameters(runnable))


def resolve_environment_reference(value: Any, settings) -> Optional[str]:
    """Resolve a whole-value ``${NAME}`` reference the way executors do (environment variable),
    falling back to the API setting of the same name. Unresolvable references return None."""
    if value is None or isinstance(value, (dict, list)):
        return None
    value = str(value).strip()
    match = ENV_REFERENCE.match(value)
    if match:
        name = match.group(1)
        resolved = os.environ.get(name) or (getattr(settings, name, None) if name in type(settings).model_fields else None)
        return str(resolved).strip() if resolved else None
    return None if "${" in value else value


def check_secret_policy(yaml_text: str, nodes: Any = None) -> None:
    """Reject literal credentials in a pipeline definition or its visual nodes."""
    found = find_literal_secrets(parse_pipeline_yaml(yaml_text))
    if nodes:
        found += find_literal_secrets(nodes, "nodes")
    if found:
        raise PipelineDefinitionError(
            "Credential settings must reference a secret instead of holding a literal value. "
            "Use ${keyvault:<secret-name>} (recommended) or ${ENV_VAR}. Offending settings: "
            + ", ".join(found[:20])
        )


def redact_pipeline_document(doc: dict) -> dict:
    """Return a pipeline document safe to return to callers (literal credentials masked)."""
    out = dict(doc)
    for field in ("yaml", "approved_yaml"):
        text = out.get(field)
        if not text:
            continue
        try:
            parsed = yaml.safe_load(text)
        except yaml.YAMLError:
            continue
        redacted, count = redact_secrets(parsed)
        if count:
            out[field] = yaml.safe_dump(redacted, sort_keys=False)
    for field in ("nodes", "edges"):
        if out.get(field):
            out[field], _ = redact_secrets(out[field])
    return out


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


def _is_path_like_key(key: str) -> bool:
    lowered = key.lower()
    tokens = set(re.split(r"[^a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", key).lower()))
    return bool(tokens & _PATH_LIKE_TOKENS) or lowered.endswith(("path", "url", "uri"))


def _check_data_keys(value: Any, location: str) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str) or _is_path_like_key(key):
                raise ExecutionRequestError(f"{location}: field '{key}' is not allowed in caller-supplied data")
            _check_data_keys(item, f"{location}.{key}")
    elif isinstance(value, list):
        for item in value:
            _check_data_keys(item, location)


def _normalise_blob_path(path: Any, location: str) -> str:
    if not isinstance(path, str) or not path.strip() or len(path) > MAX_PATH_LENGTH:
        raise ExecutionRequestError(f"{location}.path must be a non-empty string")
    if "\\" in path or path.startswith("/") or any(ord(ch) < 32 for ch in path):
        raise ExecutionRequestError(f"{location}.path must be a relative blob path")
    normalised = posixpath.normpath(path)
    if normalised.startswith("..") or "/../" in f"/{normalised}/" or normalised in (".", ""):
        raise ExecutionRequestError(f"{location}.path must not traverse outside the container")
    return normalised


def _validate_content_item(index: int, item: Any, settings) -> dict:
    location = f"inputs.content[{index}]"
    if not isinstance(item, dict):
        raise ExecutionRequestError(f"{location} must be an object")
    extra = set(item) - {"id", "data"}
    if extra:
        raise ExecutionRequestError(f"{location}: unsupported fields {sorted(extra)}")

    identifier = item.get("id")
    if not isinstance(identifier, dict):
        raise ExecutionRequestError(f"{location}.id is required")
    extra = set(identifier) - _IDENTIFIER_KEYS
    if extra:
        raise ExecutionRequestError(f"{location}.id: unsupported fields {sorted(extra)}")

    source_type = identifier.get("source_type") or "azure_blob"
    if source_type not in settings.EXECUTION_ALLOWED_CONTENT_SOURCE_TYPES:
        raise ExecutionRequestError(f"{location}.id.source_type '{source_type}' is not allowed")

    container = identifier.get("container")
    path = identifier.get("path")
    if source_type == "azure_blob":
        allowed = settings.EXECUTION_ALLOWED_CONTAINERS
        container = container or (allowed[0] if allowed else None)
        if not container or container not in allowed:
            raise ExecutionRequestError(f"{location}.id.container is not allowed")
        path = _normalise_blob_path(path, f"{location}.id")

    metadata = identifier.get("metadata") or {}
    if not isinstance(metadata, dict) or any(isinstance(v, (dict, list)) for v in metadata.values()):
        raise ExecutionRequestError(f"{location}.id.metadata must be a flat object")

    source_name = str(identifier.get("source_name") or "").strip()
    if source_type == "azure_blob":
        account = settings.BLOB_STORAGE_ACCOUNT_NAME
        if source_name and source_name.lower() != (account or "").lower():
            raise ExecutionRequestError(f"{location}.id.source_name must be this deployment's storage account")
        source_name = account

    canonical_id = str(identifier.get("canonical_id") or path or f"item-{index}")
    normalised_id = {
        "canonical_id": canonical_id,
        "unique_id": str(identifier.get("unique_id") or canonical_id),
        "source_name": source_name or "request",
        "source_type": source_type,
        "container": container,
        "path": path,
        "filename": identifier.get("filename") or (posixpath.basename(path) if path else None),
        "metadata": metadata,
    }

    data = item.get("data") or {}
    if not isinstance(data, dict):
        raise ExecutionRequestError(f"{location}.data must be an object")
    _check_data_keys(data, f"{location}.data")
    return {"id": normalised_id, "data": data}


def _validate_parameter_value(name: str, value: Any) -> Any:
    if isinstance(value, bool) or isinstance(value, (int, float)):
        return value
    if not isinstance(value, str):
        raise ExecutionRequestError(f"Parameter '{name}' must be a string, number or boolean")
    if len(value) > MAX_PARAMETER_LENGTH:
        raise ExecutionRequestError(f"Parameter '{name}' exceeds {MAX_PARAMETER_LENGTH} characters")
    if "${" in value or any(ord(ch) < 32 and ch not in "\t" for ch in value):
        raise ExecutionRequestError(f"Parameter '{name}' contains disallowed characters")
    return value


def validate_execution_inputs(inputs: Any, definition: dict, settings) -> dict:
    """Validate a caller's inputs against the pipeline contract and return the normalised inputs."""
    inputs = inputs or {}
    if not isinstance(inputs, dict):
        raise ExecutionRequestError("inputs must be an object")
    extra = set(inputs) - {"content", "parameters"}
    if extra:
        raise ExecutionRequestError(f"Unsupported inputs {sorted(extra)}; use 'content' and 'parameters'")

    content = inputs.get("content") or []
    if not isinstance(content, list):
        raise ExecutionRequestError("inputs.content must be a list")
    if len(content) > settings.EXECUTION_MAX_CONTENT_ITEMS:
        raise ExecutionRequestError(f"inputs.content exceeds {settings.EXECUTION_MAX_CONTENT_ITEMS} items")
    normalised_content = [_validate_content_item(i, item, settings) for i, item in enumerate(content)]

    parameters = inputs.get("parameters") or {}
    if not isinstance(parameters, dict):
        raise ExecutionRequestError("inputs.parameters must be an object")
    declared = declared_parameters(definition)
    undeclared = sorted(set(parameters) - declared)
    if undeclared:
        raise ExecutionRequestError(f"Parameters not declared by the pipeline: {undeclared}")
    missing = sorted(declared - set(parameters))
    if missing:
        raise ExecutionRequestError(f"Missing required parameters: {missing}")
    normalised_parameters = {name: _validate_parameter_value(name, value) for name, value in parameters.items()}

    return {"content": normalised_content, "parameters": normalised_parameters}


def apply_runtime_values(definition: dict, parameters: dict, execution_id: str, pipeline_id: str) -> dict:
    """Return a copy of the definition with ``${inputs.*}`` and ``${execution.*}`` placeholders filled."""
    execution_values = {"id": execution_id, "pipeline_id": pipeline_id}

    def _fill(value: Any) -> Any:
        if isinstance(value, dict):
            return {k: _fill(v) for k, v in value.items()}
        if isinstance(value, list):
            return [_fill(v) for v in value]
        if not isinstance(value, str):
            return value
        whole = PARAMETER_PLACEHOLDER.fullmatch(value)
        if whole:
            return parameters[whole.group(1)]
        value = PARAMETER_PLACEHOLDER.sub(lambda m: str(parameters[m.group(1)]), value)
        return EXECUTION_PLACEHOLDER.sub(lambda m: execution_values[m.group(1)], value)

    return _fill(copy.deepcopy(definition))


# region saved-pipeline references (subpipeline steps with settings.pipeline_id)

SavedPipelineLoader = Callable[[str], Awaitable[Any]]


class SubpipelineReferenceError(ExecutionRequestError):
    """A ``subpipeline`` step references a saved pipeline that cannot run."""


def _is_disabled(settings: dict) -> bool:
    enabled = settings.get("enabled", True)
    if isinstance(enabled, str):
        return enabled.strip().lower() in ("false", "0", "no", "off")
    return enabled is False


def _walk_subpipeline_steps(value: Any) -> Iterable[dict]:
    """Every enabled ``subpipeline`` step anywhere in a definition (inline, nested and sibling pipelines)."""
    if isinstance(value, list):
        for item in value:
            yield from _walk_subpipeline_steps(item)
    elif isinstance(value, dict):
        settings = value.get("settings")
        if value.get("type") in SUBPIPELINE_TYPES and isinstance(settings, dict):
            if _is_disabled(settings):
                return
            yield value
            if settings.get("pipeline_id") not in (None, ""):
                return  # the reference is authoritative; an inline definition next to it never runs
        for item in value.values():
            yield from _walk_subpipeline_steps(item)


def saved_pipeline_references(definition: Any) -> list[tuple[str, Any]]:
    """``(step id, pipeline_id)`` of every enabled ``subpipeline`` step that references a saved pipeline."""
    return [(str(step.get("id") or "?"), step["settings"]["pipeline_id"])
            for step in _walk_subpipeline_steps(definition)
            if step["settings"].get("pipeline_id") not in (None, "")]


def _undefined_named_subpipelines(definition: dict) -> list[str]:
    """Sub-pipelines a definition uses by name that it doesn't define itself (inline or under ``subpipelines:``)."""
    defined: set[str] = set()

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            for nested in value.get(NESTED_PIPELINES_KEY) or []:
                if isinstance(nested, dict) and isinstance(nested.get("name"), str):
                    defined.add(nested["name"])
            for item in value.values():
                collect(item)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    collect(definition)
    used = {step["settings"]["pipeline"] for step in _walk_subpipeline_steps(definition)
            if step["settings"].get("pipeline_id") in (None, "") and isinstance(step["settings"].get("pipeline"), str)}
    return sorted(used - defined)


def _check_pipeline_id(step_id: str, pipeline_id: Any) -> str:
    if (not isinstance(pipeline_id, str) or not pipeline_id.strip() or len(pipeline_id) > MAX_PIPELINE_ID_LENGTH
            or "${" in pipeline_id or any(ord(ch) < 32 for ch in pipeline_id)):
        raise SubpipelineReferenceError(f"Sub-pipeline step '{step_id}': settings.pipeline_id must be the literal id "
                                        "of a saved pipeline")
    return pipeline_id.strip()


async def resolve_saved_pipeline_references(
    runnable: dict,
    root_pipeline_id: str,
    load_pipeline: SavedPipelineLoader,
    approval_required: bool,
    max_depth: int = MAX_SUBPIPELINE_DEPTH,
    allowed_pipelines: Iterable[str] = (),
) -> dict[str, dict]:
    """Resolve the saved pipelines referenced (recursively) by ``subpipeline`` steps of a runnable.

    Each referenced pipeline must exist, be on ``allowed_pipelines`` (by id or name) when that list is
    not empty, and be enabled; the approved revision is used when approval is required, otherwise the
    current one. Referenced pipelines may not declare ``${inputs.*}``
    parameters and must define the sub-pipelines they use by name themselves. References are followed
    at most ``max_depth`` levels deep; cycles are rejected.

    Returns the snapshots to freeze on the execution: ``{pipeline_id: {name, revision, yaml}}``.

    Raises:
        SubpipelineReferenceError: with a message that names the step and the referenced pipeline.
    """
    snapshots: dict[str, dict] = {}
    heights: dict[str, int] = {}
    allowed = set(allowed_pipelines or ())

    async def load(step_id: str, pipeline_id: str) -> dict:
        pipeline = await load_pipeline(pipeline_id)
        label = f"Sub-pipeline step '{step_id}' references pipeline '{pipeline_id}'"
        if pipeline is None:
            raise SubpipelineReferenceError(f"{label}, which does not exist")
        if allowed and pipeline.id not in allowed and pipeline.name not in allowed:
            raise SubpipelineReferenceError(f"{label}, which is not allowed by EXECUTION_ALLOWED_PIPELINES")
        label = f"{label} ('{pipeline.name}')"
        if pipeline.enabled is False:
            raise SubpipelineReferenceError(f"{label}, which is disabled")
        yaml_text, revision = runnable_yaml(pipeline, approval_required)
        if not yaml_text:
            raise SubpipelineReferenceError(f"{label}, which has no approved revision")
        try:
            definition = get_pipeline_definition(parse_pipeline_yaml(yaml_text), pipeline.name)
        except PipelineDefinitionError as e:
            raise SubpipelineReferenceError(f"{label}, whose definition is invalid: {e}") from e
        parameters = declared_parameters(definition)
        if parameters:
            placeholders = ", ".join("${inputs.%s}" % p for p in sorted(parameters))
            raise SubpipelineReferenceError(f"{label}, which declares input parameters ({placeholders}); "
                                            "referenced pipelines cannot receive parameters")
        undefined = _undefined_named_subpipelines(definition)
        if undefined:
            raise SubpipelineReferenceError(
                f"{label}, which uses sub-pipelines it doesn't define ({', '.join(undefined)}); a referenced "
                "pipeline must define its sub-pipelines inline or under 'subpipelines:', or reference saved "
                "pipelines by pipeline_id")
        snapshots[pipeline_id] = {"name": pipeline.name, "revision": revision, "yaml": yaml_text}
        return definition

    async def visit(step_id: str, pipeline_id: str, ancestors: list[str]) -> int:
        """Height of the reference tree below ``pipeline_id`` (1 for a pipeline without references)."""
        chain = " -> ".join([*ancestors, pipeline_id])
        if pipeline_id in ancestors:
            raise SubpipelineReferenceError(f"Sub-pipeline references form a cycle: {chain}")
        depth = len(ancestors)
        if depth + heights.get(pipeline_id, 1) - 1 > max_depth:
            raise SubpipelineReferenceError(
                f"Sub-pipeline references are nested more than {max_depth} levels deep: {chain}")
        if pipeline_id in heights:
            return heights[pipeline_id]
        definition = await load(step_id, pipeline_id)
        height = 1
        for child_step, child_id in saved_pipeline_references(definition):
            child_id = _check_pipeline_id(child_step, child_id)
            height = max(height, 1 + await visit(child_step, child_id, [*ancestors, pipeline_id]))
        heights[pipeline_id] = height
        return height

    for step_id, pipeline_id in saved_pipeline_references(runnable):
        await visit(step_id, _check_pipeline_id(step_id, pipeline_id), [root_pipeline_id])
    return snapshots


def make_saved_pipeline_resolver(snapshots: dict, execution_id: str, pipeline_id: str) -> Callable[[dict], Optional[dict]]:
    """A library ``pipeline_resolver`` that serves saved-pipeline references from frozen snapshots.

    Returns the referenced definition named ``saved_<pipeline_id>`` with ``${execution.*}`` filled
    with the parent execution's values, or None for steps without ``pipeline_id``. No database access.
    """
    snapshots = dict(snapshots or {})

    def resolve(settings: dict) -> Optional[dict]:
        reference = (settings or {}).get("pipeline_id")
        if reference in (None, ""):
            return None
        snapshot = snapshots.get(str(reference).strip())
        if snapshot is None:
            raise PipelineDefinitionError(f"Sub-pipeline reference '{reference}' was not resolved when the "
                                          "execution was accepted")
        definition = get_pipeline_definition(parse_pipeline_yaml(snapshot["yaml"]), snapshot.get("name"))
        definition = apply_runtime_values(definition, {}, execution_id, pipeline_id)
        definition["name"] = f"{SAVED_PIPELINE_NAME_PREFIX}{str(reference).strip()}"
        return definition

    return resolve

# endregion
