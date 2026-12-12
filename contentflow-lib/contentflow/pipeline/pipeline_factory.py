"""
Pipeline factory for creating pipelines from configurations.

This module provides the PipelineFactory class that turns declarative pipeline definitions
(YAML/dicts) into Agent Framework workflows (pipelines).

Executors are created dynamically from the executor catalog (ExecutorRegistry). The graph is
built from either ``execution_sequence`` (a linear chain) or ``edges``:

- sequential: ``{from: a, to: b}``
- parallel fan-out: ``{from: a, to: [b, c], type: parallel}``
- join fan-in: ``{from: [b, c], to: d, type: join}``
- conditional: ``{from: a, to: [{target: b, condition: "..."}, {target: c, default: true}]}`` or
  ``{from: a, to: b, condition: "..."}`` — items are routed per item to the targets whose
  condition matches (see ``BaseExecutor.set_output_routes``).

Executors with ``enabled: false`` are bypassed: their predecessors are connected to their
successors. Sub-pipelines (``type: subpipeline``) run a nested pipeline defined in the same
document, under the pipeline's ``subpipelines:`` key, or inline.
"""

import copy
import inspect
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Awaitable, Callable, Dict, List, Optional, Set, Tuple, Union

import yaml
from agent_framework import Workflow, WorkflowBuilder

from ..executors import ExecutorRegistry, ExecutorInstanceConfig
from ..executors.pass_through import PassThroughExecutor
from ..executors.subpipeline_executor import SubPipelineExecutor
from ..utils.secure_condition_evaluator import SecureConditionEvaluator

logger = logging.getLogger("contentflow.lib.pipeline.factory")

SUBPIPELINE_TYPE = "subpipeline"
EXECUTOR_TYPE_ALIASES = {"sub-pipeline": SUBPIPELINE_TYPE, "sub_pipeline": SUBPIPELINE_TYPE}
EDGE_TYPES = ("sequential", "parallel", "join", "conditional")
NESTED_PIPELINES_KEY = "subpipelines"

# Resolves a sub-pipeline that references a saved pipeline (``settings.pipeline_id``, written by the web
# UI) or that is not defined in the document. Receives the sub-pipeline step settings and returns a single
# pipeline definition dict with a unique ``name`` (the API and worker use ``saved_<pipeline_id>``), or None.
PipelineResolver = Callable[[Dict[str, Any]], Union[Optional[Dict[str, Any]], Awaitable[Optional[Dict[str, Any]]]]]

EXECUTION_PLACEHOLDER = re.compile(r"\$\{execution\.(id|pipeline_id)\}")

PIPELINE_ID_WITHOUT_RESOLVER = (
    "pipeline_id references are resolved by the API/worker; define the pipeline in the document for library runs"
)


class PipelineDefinitionError(ValueError):
    """The pipeline definition is invalid (unknown edge type, bad reference, invalid condition, ...)."""


@dataclass
class _Route:
    target: str
    condition: Optional[str] = None


@dataclass
class _OutGroup:
    source: str
    routes: List[_Route]


@dataclass
class _JoinGroup:
    sources: List[str]
    target: str


@dataclass
class _Graph:
    nodes: List[str]
    outs: List[_OutGroup] = field(default_factory=list)
    joins: List[_JoinGroup] = field(default_factory=list)
    passthrough: Set[str] = field(default_factory=set)


def _is_disabled(exec_def: Dict[str, Any]) -> bool:
    enabled = (exec_def.get("settings") or {}).get("enabled", True)
    if isinstance(enabled, str):
        return enabled.strip().lower() in ("false", "0", "no", "off")
    return enabled is False


def _and_conditions(*conditions: Optional[str]) -> Optional[str]:
    present = [c for c in conditions if c]
    if not present:
        return None
    if len(present) == 1:
        return present[0]
    return " and ".join(f"({c})" for c in present)


def _normalise_type(executor_type: str) -> str:
    return EXECUTOR_TYPE_ALIASES.get(executor_type, executor_type)


def _iter_strings(value: Any):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from _iter_strings(child)
    elif isinstance(value, list):
        for child in value:
            yield from _iter_strings(child)


def _referenced_subpipelines(definition: Dict[str, Any], resolved_ids: Optional[Dict[str, str]] = None) -> List[str]:
    """Names of the pipelines a definition's sub-pipeline steps use.

    A ``pipeline_id`` reference is authoritative: it maps to the name its resolved definition was registered
    under (when already resolved) and its display name in ``settings.pipeline`` is ignored.
    """
    names = []
    for exec_def in definition.get("executors") or []:
        if not isinstance(exec_def, dict):
            continue
        if _normalise_type(exec_def.get("type", "")) == SUBPIPELINE_TYPE:
            settings = exec_def.get("settings") or {}
            pipeline_id = settings.get("pipeline_id")
            if pipeline_id:
                resolved = (resolved_ids or {}).get(str(pipeline_id))
                if resolved:
                    names.append(resolved)
                continue
            ref = settings.get("pipeline")
            if isinstance(ref, str):
                names.append(ref)
    return names


class PipelineFactory:
    """
    Factory for creating Agent Framework workflows (pipelines).
    
    This factory provides methods to:
    - Load pipeline configurations from YAML files, documents or definition dicts
    - Create pipelines from configurations
    - Build pipeline graphs from executor sequences or edges (including conditional edges)
    - Support dynamic (catalog) executor loading
    
    Example (Dynamic - executor catalog):
        ```python
        factory = PipelineFactory.from_config_file(
            "pipeline_config.yaml",
            executor_catalog_path="executor_catalog.yaml"
        )
        pipeline = await factory.create_pipeline("document_processing")
        ```
    """
    
    def __init__(
        self,
        executor_registry: Optional[ExecutorRegistry] = None,
        pipeline_resolver: Optional[PipelineResolver] = None,
    ):
        """
        Initialize the pipeline factory.
        
        Args:
            executor_registry: Registry of executor configurations (for dynamic loading).
                Defaults to the library's executor catalog.
            pipeline_resolver: Optional callable that resolves sub-pipelines that are not defined
                in the document. It receives the sub-pipeline step settings and returns a pipeline
                definition dict (or None).
        """
        self.executor_registry = (
            executor_registry if executor_registry is not None else ExecutorRegistry.load_default_catalog()
        )
        self.pipeline_resolver = pipeline_resolver
        
        # Loaded pipeline definitions by name
        self._pipeline_configs: Dict[str, Dict[str, Any]] = {}
        # Name of the pipeline to run when the caller does not name one
        self.main_pipeline_name: Optional[str] = None
        # Saved pipelines resolved through the resolver: pipeline_id -> registered name
        self._resolved_pipeline_ids: Dict[str, str] = {}
        # Values for ${execution.id} / ${execution.pipeline_id} placeholders that the host has not filled
        # (set by PipelineExecutor for library runs; the API and worker fill them before the library sees them)
        self.execution_values: Optional[Dict[str, str]] = None
        
        self._condition_evaluator = SecureConditionEvaluator()
        
        logger.info("PipelineFactory initialized.")
    
    # ------------------------------------------------------------------
    # Loading
    # ------------------------------------------------------------------
    
    @staticmethod
    def _load_registry(executor_catalog_path: Optional[Union[str, Path]]) -> ExecutorRegistry:
        if executor_catalog_path:
            registry = ExecutorRegistry.load_from_yaml(str(executor_catalog_path))
            logger.info(f"Loaded executor catalog: {len(registry)} executors")
        else:
            registry = ExecutorRegistry.load_default_catalog()
            logger.info(f"Loaded default executor catalog: {len(registry)} executors")
        return registry
    
    @staticmethod
    def is_pipeline_document(data: Any) -> bool:
        """True for a whole pipeline document (``pipeline:`` and/or ``pipelines:``) rather than one definition."""
        return (
            isinstance(data, dict)
            and "executors" not in data
            and (isinstance(data.get("pipeline"), dict) or isinstance(data.get("pipelines"), list))
        )
    
    def _register_definition(self, definition: Dict[str, Any], nested: bool = False, override: bool = False) -> None:
        if not isinstance(definition, dict) or not definition.get("name"):
            raise PipelineDefinitionError("Every pipeline definition needs a 'name'")
        name = definition["name"]
        existing = self._pipeline_configs.get(name)
        if existing is not None and existing is not definition:
            if existing == definition:
                return
            if override:
                logger.warning(f"Pipeline '{name}' is replaced by the resolved saved pipeline of the same name")
            elif nested:
                logger.warning(f"Sub-pipeline '{name}' is defined more than once; using the first definition")
                return
            logger.warning(f"Pipeline '{name}' is defined more than once; the last definition wins")
        self._pipeline_configs[name] = definition
        for nested_definition in definition.get(NESTED_PIPELINES_KEY) or []:
            self._register_definition(nested_definition, nested=True)
    
    def load_document(self, document: Dict[str, Any], pipeline_name: Optional[str] = None) -> str:
        """
        Register every pipeline of a document and return the name of the pipeline to run.
        
        A document has a ``pipeline:`` definition and/or a ``pipelines:`` list. The pipeline to run is
        ``pipeline_name`` when given, else the ``pipeline:`` definition, else the only pipeline of the
        list that no other pipeline uses as a sub-pipeline.
        """
        if not isinstance(document, dict):
            raise PipelineDefinitionError("A pipeline document must be a mapping")
        pipelines = document.get("pipelines") or []
        if not isinstance(pipelines, list):
            raise PipelineDefinitionError("'pipelines' must be a list of pipeline definitions")
        for definition in pipelines:
            self._register_definition(definition)
        main = document.get("pipeline")
        if main is not None:
            self._register_definition(main)
        
        if pipeline_name:
            if pipeline_name not in self._pipeline_configs:
                raise PipelineDefinitionError(
                    f"Pipeline '{pipeline_name}' not found. Available: {list(self._pipeline_configs)}"
                )
            selected = pipeline_name
        elif main is not None:
            selected = main["name"]
        else:
            referenced = {ref for d in pipelines for ref in _referenced_subpipelines(d)}
            roots = [d["name"] for d in pipelines if d["name"] not in referenced]
            if len(pipelines) == 1:
                selected = pipelines[0]["name"]
            elif len(roots) == 1:
                selected = roots[0]
            else:
                raise PipelineDefinitionError(
                    "The document defines several pipelines; name the one to run "
                    f"(candidates: {roots or [d['name'] for d in pipelines]})"
                )
        self.main_pipeline_name = selected
        return selected
    
    @classmethod
    def from_pipeline_definition_dict(
        cls,
        pipeline_definition: Dict[str, Any],
        executor_catalog_path: Optional[Union[str, Path]] = None,
        pipeline_name: Optional[str] = None,
        pipeline_resolver: Optional[PipelineResolver] = None,
    ) -> "PipelineFactory":
        """
        Create a PipelineFactory from a pipeline definition dictionary or a whole pipeline document.
        
        Pipeline definition dict format:
        ```python
        {
            "name": "document_processing",
            "executors": [
                {"id": "retrieve_content", "type": "content_retriever"},
                {"id": "extract_content", "type": "pdf_extractor"}
            ],
            "execution_sequence": ["retrieve_content", "extract_content"],
            # or "edges": [{"from": "retrieve_content", "to": "extract_content"}]
            # optional nested sub-pipelines referenced by `subpipeline` steps:
            "subpipelines": [{"name": "per_document", "executors": [...], ...}]
        }
        ```
        
        A parsed YAML document (``{"pipeline": {...}}`` and/or ``{"pipelines": [...]}``) is also
        accepted; every pipeline in it is available as a sub-pipeline.
        
        Args:
            pipeline_definition: Dict with a pipeline definition, or a whole pipeline document
            executor_catalog_path: Optional path to executor catalog YAML (default: library catalog)
            pipeline_name: Pipeline to run when a document with several pipelines is given
            pipeline_resolver: Optional resolver for sub-pipelines not defined in the document
            
        Returns:
            Configured PipelineFactory instance
        """
        logger.info("Creating PipelineFactory from config dict.")
        factory = cls(
            executor_registry=cls._load_registry(executor_catalog_path),
            pipeline_resolver=pipeline_resolver,
        )
        if cls.is_pipeline_document(pipeline_definition):
            selected = factory.load_document(pipeline_definition, pipeline_name)
        else:
            factory._register_definition(pipeline_definition)
            selected = pipeline_name or pipeline_definition["name"]
            if selected not in factory._pipeline_configs:
                raise PipelineDefinitionError(f"Pipeline '{selected}' not found")
            factory.main_pipeline_name = selected
        logger.info(f"Loaded pipeline configuration: {selected}")
        return factory
    
    @classmethod
    def from_config_file(
        cls,
        pipeline_config_path: Union[str, Path],
        executor_catalog_path: Optional[Union[str, Path]] = None,
        pipeline_resolver: Optional[PipelineResolver] = None,
    ) -> "PipelineFactory":
        """
        Create a PipelineFactory from a YAML configuration file.
        
        Configuration file format (``pipeline:`` and/or ``pipelines:``):
        ```yaml
        pipelines:
          - name: document_processing
            executors:
              - id: retrieve_content
                type: content_retriever
              - id: extract_content
                type: pdf_extractor
            execution_sequence: [retrieve_content, extract_content]
        ```
        
        Args:
            pipeline_config_path: Path to YAML configuration file
            executor_catalog_path: Optional path to executor catalog YAML
            pipeline_resolver: Optional resolver for sub-pipelines not defined in the file
            
        Returns:
            Configured PipelineFactory instance
        """
        logger.info(f"Creating PipelineFactory from config: {pipeline_config_path}")
        
        with open(pipeline_config_path, 'r') as f:
            config_data = yaml.safe_load(f)
        
        factory = cls(
            executor_registry=cls._load_registry(executor_catalog_path),
            pipeline_resolver=pipeline_resolver,
        )
        if not isinstance(config_data, dict):
            raise PipelineDefinitionError(f"{pipeline_config_path}: expected a mapping with 'pipeline' or 'pipelines'")
        try:
            factory.load_document(config_data)
        except PipelineDefinitionError:
            # Several independent pipelines: the caller names the one to run
            factory.main_pipeline_name = None
        
        logger.info(f"Loaded {len(factory._pipeline_configs)} pipeline configurations")
        return factory
    
    # ------------------------------------------------------------------
    # Building
    # ------------------------------------------------------------------
    
    async def create_pipeline(
        self,
        pipeline_name: str,
        max_iterations: int = 100
    ) -> Workflow:
        """
        Create a pipeline from configuration.
        
        Note: Returns an agent_framework.Workflow instance (implementation detail).
        
        Args:
            pipeline_name: Name of the pipeline to create
            max_iterations: Maximum pipeline iterations (supersteps)
            
        Returns:
            Configured Agent Framework Workflow representing the pipeline
            
        Raises:
            ValueError: If pipeline not found or configuration is invalid
        """
        if pipeline_name not in self._pipeline_configs:
            raise ValueError(
                f"Pipeline '{pipeline_name}' not found in configurations. "
                f"Available: {list(self._pipeline_configs.keys())}"
            )
        self._check_subpipeline_cycles(pipeline_name)
        logger.info(f"Creating pipeline: {pipeline_name}")
        workflow, _ = await self._build_workflow(self._pipeline_configs[pipeline_name], max_iterations)
        return workflow
    
    async def create_subpipeline_workflow(self, pipeline_name: str, max_iterations: int = 100) -> Workflow:
        """Build a nested pipeline whose workflow outputs come only from its terminal executors."""
        definition = self._pipeline_configs.get(pipeline_name)
        if definition is None:
            raise ValueError(
                f"Sub-pipeline '{pipeline_name}' not found. Define it in the same document "
                f"(pipelines list or the pipeline's '{NESTED_PIPELINES_KEY}' key) or inline. "
                f"Available: {list(self._pipeline_configs.keys())}"
            )
        workflow, _ = await self._build_workflow(definition, max_iterations, terminal_outputs_only=True)
        return workflow
    
    # Kept for backward compatibility with callers of the previous private API
    async def _create_subworkflow(self, subworkflow_name: str, max_iterations: int = 100) -> Workflow:
        return await self.create_subpipeline_workflow(subworkflow_name, max_iterations)
    
    def _check_subpipeline_cycles(self, pipeline_name: str, stack: Tuple[str, ...] = ()) -> None:
        if pipeline_name in stack:
            raise PipelineDefinitionError(f"Sub-pipeline cycle: {' -> '.join(stack + (pipeline_name,))}")
        definition = self._pipeline_configs.get(pipeline_name)
        if not definition:
            return
        for ref in _referenced_subpipelines(definition, self._resolved_pipeline_ids):
            self._check_subpipeline_cycles(ref, stack + (pipeline_name,))
    
    def uses_execution_placeholders(self) -> bool:
        """True when a loaded definition still contains ``${execution.id}`` or ``${execution.pipeline_id}``."""
        return any(EXECUTION_PLACEHOLDER.search(text) for text in _iter_strings(self._pipeline_configs))
    
    def fill_execution_placeholders(self, value: Any) -> Any:
        """Return a copy of ``value`` with ``${execution.*}`` placeholders filled from ``execution_values``."""
        values = self.execution_values
        if not values:
            return value
        
        def fill(item: Any) -> Any:
            if isinstance(item, dict):
                return {key: fill(child) for key, child in item.items()}
            if isinstance(item, list):
                return [fill(child) for child in item]
            if isinstance(item, str) and "${execution." in item:
                return EXECUTION_PLACEHOLDER.sub(lambda m: str(values.get(m.group(1), m.group(0))), item)
            return item
        
        return fill(copy.deepcopy(value))
    
    async def _build_workflow(
        self,
        pipeline_config: Dict[str, Any],
        max_iterations: int = 100,
        terminal_outputs_only: bool = False,
    ) -> Tuple[Workflow, List[str]]:
        pipeline_config = self.fill_execution_placeholders(pipeline_config)
        pipeline_name = pipeline_config.get("name", "pipeline")
        executor_defs = self._executor_definitions(pipeline_config)
        graph = self._build_graph(pipeline_config, executor_defs)
        
        factories = await self._create_executors(executor_defs, graph)
        instances: Dict[str, Any] = {}
        
        def instance(executor_id: str):
            if executor_id not in instances:
                instances[executor_id] = factories[executor_id]()
            return instances[executor_id]
        
        start_id = self._determine_start(graph, pipeline_config)
        start_instance = instance(start_id)
        
        terminal_ids = self._terminal_nodes(graph, start_id)
        builder_kwargs: Dict[str, Any] = {}
        if terminal_outputs_only:
            builder_kwargs["output_from"] = [instance(t) for t in terminal_ids]
        builder = WorkflowBuilder(
            max_iterations=max_iterations,
            name=pipeline_name,
            start_executor=start_instance,
            **builder_kwargs,
        )
        
        conditional_sources = {
            g.source for g in graph.outs if any(r.condition for r in g.routes)
        }
        
        # Sources with conditional routes: one edge per target, with per-item routing in the executor
        for source in conditional_sources:
            routes: List[_Route] = []
            for group in graph.outs:
                if group.source == source:
                    routes.extend(group.routes)
            routes = self._dedupe_routes(routes)
            join_targets = [j.target for j in graph.joins if source in j.sources]
            instance(source).set_output_routes(
                [(r.target, r.condition, False) for r in routes] + [(t, None, False) for t in join_targets]
            )
            for route in routes:
                builder.add_edge(
                    instance(source), instance(route.target),
                    condition=self._edge_condition(source, route) if route.condition else None,
                )
                logger.debug(f"Added {'conditional ' if route.condition else ''}edge: {source} -> {route.target}")
        
        for group in graph.outs:
            if group.source in conditional_sources:
                continue
            targets = [r.target for r in self._dedupe_routes(group.routes)]
            if len(targets) == 1:
                builder.add_edge(instance(group.source), instance(targets[0]))
                logger.debug(f"Added edge: {group.source} -> {targets[0]}")
            elif targets:
                builder.add_fan_out_edges(source=instance(group.source), targets=[instance(t) for t in targets])
                logger.debug(f"Added fan-out edges: {group.source} -> {targets}")
        
        for join in graph.joins:
            builder.add_fan_in_edges(sources=[instance(s) for s in join.sources], target=instance(join.target))
            logger.debug(f"Added join edge: {join.sources} -> {join.target}")
        
        workflow = builder.build()
        logger.info(
            f"Pipeline '{pipeline_name}' built with {len(instances)} executors"
            + (f" (bypassed disabled: {sorted(set(executor_defs) - set(instances))})" if set(executor_defs) - set(instances) else "")
        )
        return workflow, terminal_ids
    
    def _executor_definitions(self, pipeline_config: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
        executor_defs: Dict[str, Dict[str, Any]] = {}
        for exec_def in pipeline_config.get("executors") or []:
            if not isinstance(exec_def, dict) or not exec_def.get("id") or not exec_def.get("type"):
                raise PipelineDefinitionError(f"Every executor needs an 'id' and a 'type': {exec_def}")
            if exec_def["id"] in executor_defs:
                logger.warning(
                    f"Executor id '{exec_def['id']}' is defined more than once; the last definition wins"
                )
            executor_defs[exec_def["id"]] = exec_def
        if not executor_defs:
            raise PipelineDefinitionError(f"Pipeline '{pipeline_config.get('name')}' has no executors")
        return executor_defs
    
    def _validate_condition(self, condition: str, where: str) -> None:
        problems = self._condition_evaluator.validate_condition_string(condition)
        if problems:
            raise PipelineDefinitionError(f"{where}: invalid condition '{condition}': {problems[0]}")
    
    def _parse_edges(self, edges: List[Dict[str, Any]], known: List[str]) -> _Graph:
        graph = _Graph(nodes=[])
        for index, edge in enumerate(edges):
            where = f"edges[{index}]"
            if not isinstance(edge, dict):
                raise PipelineDefinitionError(f"{where}: an edge must be a mapping with 'from' and 'to'")
            edge_type = edge.get("type")
            if edge_type is not None and edge_type not in EDGE_TYPES:
                raise PipelineDefinitionError(
                    f"{where}: unknown edge type '{edge_type}'. Supported types: {', '.join(EDGE_TYPES)}"
                )
            source, target = edge.get("from"), edge.get("to")
            if not source or not target:
                raise PipelineDefinitionError(f"{where}: an edge needs 'from' and 'to'")
            edge_condition = edge.get("condition")
            if edge_condition:
                self._validate_condition(edge_condition, where)
            
            if isinstance(source, list):
                if edge_type not in (None, "join"):
                    raise PipelineDefinitionError(f"{where}: a list in 'from' requires type: join")
                if isinstance(target, list):
                    raise PipelineDefinitionError(f"{where}: a join edge has a single 'to' executor")
                if edge_condition:
                    raise PipelineDefinitionError(f"{where}: conditions are not supported on join edges")
                sources = [ref for ref in source if self._known_reference(ref, known, where)]
                if not self._known_reference(target, known, where) or not sources:
                    continue
                if len(sources) == 1:
                    graph.outs.append(_OutGroup(source=sources[0], routes=[_Route(target)]))
                else:
                    graph.joins.append(_JoinGroup(sources=sources, target=target))
                continue
            
            if edge_type == "join":
                raise PipelineDefinitionError(f"{where}: a join edge needs a list of executors in 'from'")
            if not self._known_reference(source, known, where):
                continue
            
            raw_targets = target if isinstance(target, list) else [target]
            if edge_type == "sequential" and len(raw_targets) > 1:
                raise PipelineDefinitionError(f"{where}: a list in 'to' requires type: parallel or conditional")
            
            routes: List[_Route] = []
            defaults: List[str] = []
            for raw in raw_targets:
                if isinstance(raw, dict):
                    target_id = raw.get("target") or raw.get("id")
                    if not target_id:
                        raise PipelineDefinitionError(f"{where}: conditional targets need a 'target' ({raw})")
                    condition = raw.get("condition")
                    if condition:
                        self._validate_condition(condition, f"{where} -> {target_id}")
                    if raw.get("default"):
                        if condition:
                            raise PipelineDefinitionError(f"{where} -> {target_id}: a default target has no condition")
                        defaults.append(target_id)
                        continue
                    routes.append(_Route(target_id, _and_conditions(edge_condition, condition)))
                else:
                    routes.append(_Route(raw, edge_condition))
            
            # A default target receives the items that match none of the conditional targets
            conditions = [r.condition for r in routes if r.condition]
            for target_id in defaults:
                negated = f"not ({' or '.join(f'({c})' for c in conditions)})" if conditions else None
                routes.append(_Route(target_id, _and_conditions(edge_condition, negated)))
            
            routes = [r for r in routes if self._known_reference(r.target, known, where)]
            if not routes:
                continue
            if edge_type == "conditional" and not any(r.condition for r in routes):
                raise PipelineDefinitionError(f"{where}: a conditional edge needs at least one condition")
            graph.outs.append(_OutGroup(source=source, routes=routes))
        # Only executors that appear in edges are part of the graph (in definition order)
        referenced = set(self._graph_nodes(graph))
        graph.nodes = [n for n in known if n in referenced]
        return graph
    
    @staticmethod
    def _known_reference(ref: Any, known: List[str], where: str) -> bool:
        """Edges that reference an undefined executor are skipped with a warning (as before)."""
        if isinstance(ref, str) and ref in known:
            return True
        logger.warning(f"{where}: references unknown executor '{ref}'; the reference is skipped")
        return False
    
    def _build_graph(self, pipeline_config: Dict[str, Any], executor_defs: Dict[str, Dict[str, Any]]) -> _Graph:
        known = list(executor_defs)
        sequence = pipeline_config.get("execution_sequence") or []
        if "edges" in pipeline_config and pipeline_config.get("edges") is not None:
            graph = self._parse_edges(pipeline_config.get("edges") or [], known)
            if not graph.outs and not graph.joins:
                # A single-executor pipeline: the start executor comes from the sequence or the first executor
                start = sequence[0] if sequence else next(iter(executor_defs))
                graph.nodes = [start]
        else:
            if not sequence and len(known) == 1:
                # A single-step pipeline needs no ordering: its only executor is the implicit sequence
                sequence = list(known)
            if not sequence:
                raise PipelineDefinitionError(
                    f"Pipeline '{pipeline_config.get('name')}' has {len(known)} executors and needs an "
                    f"execution_sequence or edges"
                )
            sequence = [e for e in sequence if self._known_reference(e, known, "execution_sequence")]
            if not sequence:
                raise PipelineDefinitionError(
                    f"Pipeline '{pipeline_config.get('name')}': execution_sequence references no defined executor"
                )
            graph = _Graph(nodes=list(dict.fromkeys(sequence)))
            for current, following in zip(sequence, sequence[1:]):
                if current == following:
                    logger.warning(f"Skipping edge from '{current}' to itself in execution sequence")
                    continue
                graph.outs.append(_OutGroup(source=current, routes=[_Route(following)]))
        
        disabled = [executor_id for executor_id in graph.nodes if _is_disabled(executor_defs[executor_id])]
        for executor_id in disabled:
            self._bypass(graph, executor_id)
        
        if not self._graph_nodes(graph):
            raise PipelineDefinitionError(f"Pipeline '{pipeline_config.get('name')}' has no enabled executors")
        return graph
    
    def _bypass(self, graph: _Graph, node: str) -> None:
        """Remove a disabled executor and connect its predecessors to its successors."""
        incoming = [(g, r) for g in graph.outs for r in g.routes if r.target == node]
        incoming_joins = [j for j in graph.joins if j.target == node]
        outgoing_groups = [g for g in graph.outs if g.source == node]
        successors = [r for g in outgoing_groups for r in g.routes]
        member_joins = [j for j in graph.joins if node in j.sources]
        is_start = not incoming and not incoming_joins
        
        bypassable = True
        if incoming_joins:
            bypassable = (
                len(incoming_joins) == 1 and not incoming and not member_joins
                and len(successors) <= 1 and all(r.condition is None for r in successors)
            )
        if member_joins and not is_start:
            bypassable = bypassable and len(incoming) == 1 and incoming[0][1].condition is None
        if is_start and (len(successors) > 1 or any(r.condition for r in successors)):
            bypassable = False
        
        if not bypassable:
            logger.warning(
                f"Executor '{node}' is disabled but cannot be removed from this graph shape; "
                f"it runs as a pass-through step"
            )
            graph.passthrough.add(node)
            return
        
        logger.info(f"Executor '{node}' is disabled; connecting its predecessors to its successors")
        
        for group, route in incoming:
            index = group.routes.index(route)
            replacement = [
                _Route(successor.target, _and_conditions(route.condition, successor.condition))
                for successor in successors
            ]
            group.routes[index:index + 1] = replacement
        
        for join in incoming_joins:
            if successors:
                join.target = successors[0].target
            else:
                graph.joins.remove(join)
        
        for join in member_joins:
            position = join.sources.index(node)
            if incoming:
                join.sources[position] = incoming[0][0].source
            else:
                join.sources.pop(position)
        
        for group in outgoing_groups:
            graph.outs.remove(group)
        graph.outs = [g for g in graph.outs if g.routes]
        
        # Joins reduced to a single source become plain edges
        for join in list(graph.joins):
            if len(join.sources) == 1:
                graph.joins.remove(join)
                graph.outs.append(_OutGroup(source=join.sources[0], routes=[_Route(join.target)]))
            elif not join.sources:
                graph.joins.remove(join)
        
        graph.nodes = [n for n in graph.nodes if n != node]
    
    def _graph_nodes(self, graph: _Graph) -> List[str]:
        nodes: List[str] = list(graph.nodes)
        for group in graph.outs:
            nodes.append(group.source)
            nodes.extend(r.target for r in group.routes)
        for join in graph.joins:
            nodes.extend(join.sources)
            nodes.append(join.target)
        return list(dict.fromkeys(nodes))
    
    def _determine_start(self, graph: _Graph, pipeline_config: Dict[str, Any]) -> str:
        nodes = self._graph_nodes(graph)
        targets = {r.target for g in graph.outs for r in g.routes} | {j.target for j in graph.joins}
        candidates = [n for n in nodes if n not in targets]
        if not candidates:
            raise PipelineDefinitionError(
                f"Pipeline '{pipeline_config.get('name')}' has no start executor (every executor has an incoming edge)"
            )
        sequence = pipeline_config.get("execution_sequence") or []
        start = next((s for s in sequence if s in candidates), candidates[0])
        if len(candidates) > 1:
            logger.warning(
                f"Pipeline '{pipeline_config.get('name')}' has several executors without incoming edges "
                f"{candidates}; starting with '{start}' (the others are not reachable)"
            )
        logger.debug(f"Start executor: {start}")
        return start
    
    def _terminal_nodes(self, graph: _Graph, start: str) -> List[str]:
        sources = {g.source for g in graph.outs if g.routes} | {s for j in graph.joins for s in j.sources}
        terminals = [n for n in self._graph_nodes(graph) if n not in sources]
        return terminals or [start]
    
    @staticmethod
    def _dedupe_routes(routes: List[_Route]) -> List[_Route]:
        seen = set()
        result = []
        for route in routes:
            key = (route.target, route.condition)
            if key not in seen:
                seen.add(key)
                result.append(route)
        return result
    
    def _edge_condition(self, source: str, route: _Route) -> Callable[[Any], bool]:
        """Agent Framework edge condition. Lists are pre-filtered per item by the source executor."""
        evaluator = self._condition_evaluator
        parsed = evaluator.parse_condition_string(route.condition)
        
        def condition(message: Any) -> bool:
            if isinstance(message, list):
                return True
            data = message.model_dump() if hasattr(message, "model_dump") else message
            return bool(evaluator.evaluate(parsed, data))
        
        condition.__name__ = f"{source}_to_{route.target}_condition"
        return condition
    
    async def _create_executors(
        self,
        executor_defs: Dict[str, Dict[str, Any]],
        graph: _Graph,
    ) -> Dict[str, Callable[[], Any]]:
        """
        Create executor factory functions for the executors used by the graph.
        
        Returns:
            Dict mapping executor IDs to callables that create executor instances
        """
        executor_factories: Dict[str, Callable[[], Any]] = {}
        
        for executor_id in self._graph_nodes(graph):
            exec_def = executor_defs[executor_id]
            executor_type = _normalise_type(exec_def["type"])
            settings = dict(exec_def.get("settings") or {})
            
            if executor_id in graph.passthrough:
                executor_factories[executor_id] = (
                    lambda i=executor_id: PassThroughExecutor(id=i, settings={"enabled": False})
                )
                continue
            
            if executor_type == SUBPIPELINE_TYPE:
                executor_factories[executor_id] = await self._subpipeline_factory(executor_id, settings)
                continue
            
            if executor_type not in self.executor_registry:
                logger.error(
                    f"Unknown executor type '{executor_type}' for '{executor_id}'. "
                    f"Available in registry: {list(self.executor_registry.list_executor_ids())}. "
                )
                raise ValueError(
                    f"Executor '{executor_id}': type '{executor_type}' not found in registry"
                )
            
            def create_executor_factory(i, t, s, r: ExecutorRegistry):
                return lambda: r.create_executor_instance(
                    executor_id=t,
                    instance_config=ExecutorInstanceConfig(id=i, type=t, settings=s)
                )
            
            executor_factories[executor_id] = create_executor_factory(
                executor_id, executor_type, settings, self.executor_registry
            )
            logger.debug(f"Created executor factory '{executor_id}' (type: {executor_type})")
        
        return executor_factories
    
    async def _call_resolver(self, settings: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        resolved = self.pipeline_resolver(settings)
        if inspect.isawaitable(resolved):
            resolved = await resolved
        return resolved
    
    def _register_resolved(self, resolved: Dict[str, Any], fallback_name: str, override: bool = False) -> str:
        """Register a definition (or a whole document) returned by the resolver and return the name to run."""
        if self.is_pipeline_document(resolved):
            nested = PipelineFactory(self.executor_registry, self.pipeline_resolver)
            main = nested.load_document(resolved)
            for nested_name, definition in nested._pipeline_configs.items():
                if override:
                    self._pipeline_configs[nested_name] = definition
                else:
                    self._pipeline_configs.setdefault(nested_name, definition)
            return main
        name = resolved.get("name") or fallback_name
        self._register_definition(dict(resolved, name=name), nested=True, override=override)
        return name
    
    async def _resolve_subpipeline(self, executor_id: str, settings: Dict[str, Any]) -> str:
        """Return the registered name of the sub-pipeline a step references (registering inline and saved definitions).
        
        Resolution order:
        1. ``settings.pipeline_id`` (a saved pipeline, authoritative over ``settings.pipeline``, which is then only a
           display name): resolved by the ``pipeline_resolver``; without a resolver the build fails.
        2. ``settings.pipeline`` as an inline definition (mapping).
        3. ``settings.pipeline`` as a name defined in the document, else asked from the resolver.
        """
        pipeline_id = settings.get("pipeline_id")
        if pipeline_id not in (None, ""):
            pipeline_id = str(pipeline_id).strip()
            if self.pipeline_resolver is None:
                raise PipelineDefinitionError(
                    f"Sub-pipeline step '{executor_id}' references saved pipeline '{pipeline_id}': "
                    f"{PIPELINE_ID_WITHOUT_RESOLVER}"
                )
            if pipeline_id in self._resolved_pipeline_ids:
                return self._resolved_pipeline_ids[pipeline_id]
            resolved = await self._call_resolver(settings)
            if not resolved or not isinstance(resolved, dict):
                raise PipelineDefinitionError(
                    f"Sub-pipeline step '{executor_id}': saved pipeline '{pipeline_id}' could not be resolved"
                )
            name = self._register_resolved(resolved, fallback_name=f"saved_{pipeline_id}", override=True)
            self._resolved_pipeline_ids[pipeline_id] = name
            return name
        
        reference = settings.get("pipeline")
        if isinstance(reference, dict):
            name = reference.get("name") or f"{executor_id}.inline"
            definition = dict(reference, name=name)
            self._register_definition(definition, nested=True)
            return name
        if not isinstance(reference, str) or not reference.strip():
            raise PipelineDefinitionError(
                f"Sub-pipeline step '{executor_id}' needs settings.pipeline (a pipeline name or an inline definition) "
                f"or settings.pipeline_id (a saved pipeline)"
            )
        name = reference.strip()
        if name in self._pipeline_configs:
            return name
        if self.pipeline_resolver is not None:
            resolved = await self._call_resolver(settings)
            if resolved:
                return self._register_resolved(resolved, fallback_name=name)
        raise PipelineDefinitionError(
            f"Sub-pipeline '{name}' used by step '{executor_id}' is not defined. Define it in the same "
            f"document (pipelines list or the pipeline's '{NESTED_PIPELINES_KEY}' key) or inline under "
            f"settings.pipeline. Available: {list(self._pipeline_configs.keys())}"
        )
    
    async def _subpipeline_factory(self, executor_id: str, settings: Dict[str, Any]) -> Callable[[], Any]:
        name = await self._resolve_subpipeline(executor_id, settings)
        self._check_subpipeline_cycles(name)
        max_iterations = int(settings.get("max_iterations") or 100)
        
        # Fail early on an invalid nested definition
        await self.create_subpipeline_workflow(name, max_iterations)
        
        config = self.executor_registry.get_executor_config(SUBPIPELINE_TYPE)
        validated = config.validate_settings(dict(settings, pipeline=name)) if config else dict(settings, pipeline=name)
        
        def factory(i=executor_id, s=validated, n=name, m=max_iterations):
            return SubPipelineExecutor(
                id=i,
                settings=s,
                workflow_builder=lambda: self.create_subpipeline_workflow(n, max_iterations=m),
            )
        
        logger.info(f"Created sub-pipeline executor factory '{executor_id}' (sub-pipeline: {name})")
        return factory
    
    def get_pipeline_names(self) -> List[str]:
        """Get list of available pipeline names."""
        return list(self._pipeline_configs.keys())
    
    def validate_pipeline_executors(
        self,
        pipeline_name: str
    ) -> Dict[str, Any]:
        """
        Validate a pipeline configuration without creating executors.
        
        Checks executor types and settings against the catalog, edge types and references,
        condition syntax and sub-pipeline references.
        
        Args:
            pipeline_name: Name of the pipeline to validate
            
        Returns:
            Validation results dict with errors and warnings
        """
        if pipeline_name not in self._pipeline_configs:
            return {
                "valid": False,
                "errors": [f"Pipeline '{pipeline_name}' not found"],
                "warnings": []
            }
        
        pipeline_config = self._pipeline_configs[pipeline_name]
        errors: List[str] = []
        warnings: List[str] = []
        
        for exec_def in pipeline_config.get('executors', []):
            executor_id = exec_def.get('id')
            executor_type = _normalise_type(exec_def.get('type', ''))
            settings = exec_def.get('settings') or {}
            
            condition = settings.get("condition")
            if condition:
                problems = self._condition_evaluator.validate_condition_string(condition)
                if problems:
                    errors.append(f"Executor '{executor_id}': invalid condition - {problems[0]}")
            
            if executor_type == SUBPIPELINE_TYPE:
                reference = settings.get("pipeline")
                if settings.get("pipeline_id") not in (None, ""):
                    # A saved-pipeline reference is resolved by the host (API/worker)
                    if not self.pipeline_resolver:
                        errors.append(f"Executor '{executor_id}': {PIPELINE_ID_WITHOUT_RESOLVER}")
                elif not reference:
                    errors.append(f"Executor '{executor_id}': settings.pipeline or settings.pipeline_id is required")
                elif isinstance(reference, str) and reference not in self._pipeline_configs and not self.pipeline_resolver:
                    errors.append(f"Executor '{executor_id}': sub-pipeline '{reference}' is not defined")
                continue
            
            if executor_type not in self.executor_registry:
                errors.append(
                    f"Executor '{executor_id}': type '{executor_type}' not found in catalog"
                )
                continue
            
            executor_config = self.executor_registry.get_executor_config(executor_type)
            unknown = sorted(set(settings) - set(executor_config.settings_schema))
            if unknown:
                warnings.append(f"Executor '{executor_id}': unknown settings {unknown} are ignored")
            try:
                executor_config.validate_settings(settings)
            except Exception as e:
                errors.append(
                    f"Executor '{executor_id}': invalid settings - {e}"
                )
        
        try:
            executor_defs = self._executor_definitions(pipeline_config)
            self._build_graph(pipeline_config, executor_defs)
        except Exception as e:
            errors.append(str(e))
        
        return {
            "valid": len(errors) == 0,
            "errors": errors,
            "warnings": warnings
        }
