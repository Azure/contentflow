import { MarkerType, type Edge } from "@xyflow/react";
import { dump, load } from "js-yaml";
import type { ExecutorWithUI } from "./executorUiMapper";
import type { ExecutorNodeConfig, PipelineNode, PipelineNodeData } from "@/types/components";

type YamlObject = Record<string, unknown>;

/** A conditional edge target (`to: [{target, condition}]`). */
export interface ConditionalTarget {
  target: string;
  condition?: string;
  [key: string]: unknown;
}

export interface PipelineYamlEdge {
  from: string | string[];
  to: string | string[] | ConditionalTarget[];
  type?: string;
  wait_strategy?: string;
  condition?: string;
  description?: string;
  [key: string]: unknown;
}

export interface PipelineYamlExecutor {
  id: string;
  name?: string;
  type: string;
  position?: { x: number; y: number };
  description?: string;
  settings?: Record<string, unknown>;
  [key: string]: unknown;
}

export interface PipelineYamlFormat {
  pipeline: {
    name?: string;
    description?: string;
    executors: PipelineYamlExecutor[];
    edges?: PipelineYamlEdge[];
    execution_sequence?: string[];
    [key: string]: unknown;
  };
}

/** Where the canvas pipeline lives inside the YAML document. */
type DefinitionLocation = { kind: "pipeline" } | { kind: "pipelines"; index: number } | { kind: "root" };

/**
 * The parsed YAML document the canvas was built from. Everything the canvas cannot model
 * (execution_sequence, variables, conditional edges, other top-level keys, other pipelines in a
 * `pipelines:` list) is written back unchanged by {@link nodesToYaml}.
 */
export interface PipelineYamlBase {
  document: YamlObject;
  location: DefinitionLocation;
}

/** Canvas edge data carried for edges that came from YAML. */
export interface PipelineEdgeData extends Record<string, unknown> {
  condition?: string;
}

type Pair = { source: string; target: string };

const EXECUTOR_KNOWN_KEYS = new Set(["id", "name", "type", "position", "description", "settings"]);
const PLAIN_EDGE_KEYS = new Set(["from", "to", "type", "wait_strategy"]);
const PLAIN_EDGE_TYPES = new Set([undefined, "sequential", "parallel", "join"]);
const EDGE_STYLE = { stroke: "hsl(var(--secondary))", strokeWidth: 2 };
const CONDITIONAL_EDGE_STYLE = { ...EDGE_STYLE, strokeDasharray: "6 4" };

const isObject = (value: unknown): value is YamlObject =>
  typeof value === "object" && value !== null && !Array.isArray(value);

const clone = <T>(value: T): T => (value === undefined ? value : (JSON.parse(JSON.stringify(value)) as T));

const asList = (value: unknown): string[] =>
  Array.isArray(value) ? value.filter((v): v is string => typeof v === "string") : typeof value === "string" ? [value] : [];

const pairKey = (source: string, target: string) => `${source}->${target}`;

/** Targets of an edge definition, with the per-target condition when the edge is conditional. */
const edgeTargets = (edge: PipelineYamlEdge): { target: string; condition?: string }[] => {
  const edgeCondition = typeof edge.condition === "string" ? edge.condition : undefined;
  if (Array.isArray(edge.to)) {
    return (edge.to as unknown[]).flatMap((item) => {
      if (typeof item === "string") return [{ target: item, condition: edgeCondition }];
      if (isObject(item) && typeof item.target === "string") {
        return [{ target: item.target, condition: typeof item.condition === "string" ? item.condition : edgeCondition }];
      }
      return [];
    });
  }
  return typeof edge.to === "string" ? [{ target: edge.to, condition: edgeCondition }] : [];
};

/** Expand an edge definition into its (source, target) pairs. */
const edgePairs = (edge: PipelineYamlEdge): (Pair & { condition?: string })[] =>
  asList(edge.from).flatMap((source) => edgeTargets(edge).map(({ target, condition }) => ({ source, target, condition })));

/** An edge definition the canvas grouping reproduces exactly (no conditions, no extra keys). */
const isPlainEdge = (edge: PipelineYamlEdge): boolean =>
  Object.keys(edge).every((key) => PLAIN_EDGE_KEYS.has(key)) &&
  PLAIN_EDGE_TYPES.has(edge.type) &&
  (edge.wait_strategy === undefined || edge.wait_strategy === "all") &&
  (!Array.isArray(edge.to) || (edge.to as unknown[]).every((item) => typeof item === "string"));

const sequencePairs = (sequence: unknown): Pair[] => {
  const ids = asList(sequence);
  return ids.slice(1).map((target, index) => ({ source: ids[index], target }));
};

/**
 * Locate the pipeline definition shown on the canvas. For a `pipelines:` list this is the entry
 * named like the saved pipeline, else the first entry no other entry uses as a sub-pipeline.
 */
const locateDefinition = (document: YamlObject, preferredName?: string): DefinitionLocation => {
  if (Array.isArray(document.pipelines) && document.pipelines.length > 0) {
    const pipelines = document.pipelines as unknown[];
    const named = preferredName ? pipelines.findIndex((p) => isObject(p) && p.name === preferredName) : -1;
    if (named >= 0) return { kind: "pipelines", index: named };
    const referenced = new Set<string>();
    pipelines.forEach((p) => {
      if (!isObject(p) || !Array.isArray(p.executors)) return;
      (p.executors as unknown[]).forEach((e) => {
        if (isObject(e) && isObject(e.settings) && typeof e.settings.pipeline === "string") {
          referenced.add(e.settings.pipeline);
        }
      });
    });
    const main = pipelines.findIndex((p) => isObject(p) && typeof p.name === "string" && !referenced.has(p.name));
    return { kind: "pipelines", index: main >= 0 ? main : 0 };
  }
  if (isObject(document.pipeline)) return { kind: "pipeline" };
  return { kind: "root" };
};

const getDefinition = (base: PipelineYamlBase): YamlObject => {
  const { document, location } = base;
  if (location.kind === "pipeline") return document.pipeline as YamlObject;
  if (location.kind === "pipelines") return (document.pipelines as YamlObject[])[location.index];
  return document;
};

/**
 * Group (source, target) pairs the way the canvas always has: one source to several targets is a
 * parallel edge, several sources into one target a join (wait for all), everything else sequential.
 */
const groupPairs = (pairs: Pair[]): PipelineYamlEdge[] => {
  const targetsBySource = new Map<string, string[]>();
  const sourcesByTarget = new Map<string, string[]>();
  pairs.forEach(({ source, target }) => {
    targetsBySource.set(source, [...(targetsBySource.get(source) ?? []), target]);
    sourcesByTarget.set(target, [...(sourcesByTarget.get(target) ?? []), source]);
  });

  const result: PipelineYamlEdge[] = [];
  const processed = new Set<string>();
  pairs.forEach(({ source, target }) => {
    const sourceTargets = targetsBySource.get(source) ?? [];
    const targetSources = sourcesByTarget.get(target) ?? [];
    if (sourceTargets.length > 1) {
      const key = `${source}->[${[...sourceTargets].sort().join(",")}]`;
      if (!processed.has(key)) {
        result.push({ from: source, to: sourceTargets, type: "parallel" });
        processed.add(key);
      }
    } else if (targetSources.length > 1) {
      const key = `[${[...targetSources].sort().join(",")}]->${target}`;
      if (!processed.has(key)) {
        result.push({ from: targetSources, to: target, type: "join", wait_strategy: "all" });
        processed.add(key);
      }
    } else {
      const key = pairKey(source, target);
      if (!processed.has(key)) {
        result.push({ from: source, to: target, type: "sequential" });
        processed.add(key);
      }
    }
  });
  return result;
};

/**
 * Keep the parts of an advanced edge definition (conditional routing, wait_strategy any, extra
 * keys) whose connections still exist on the canvas. Returns null when none remain.
 */
const shrinkEdge = (edge: PipelineYamlEdge, canvas: Set<string>): PipelineYamlEdge | null => {
  const sources = asList(edge.from);
  const exists = (target: string) => sources.some((source) => canvas.has(pairKey(source, target)));
  let to: PipelineYamlEdge["to"];
  if (Array.isArray(edge.to)) {
    const kept = (edge.to as unknown[]).filter((item) =>
      typeof item === "string" ? exists(item) : isObject(item) && typeof item.target === "string" && exists(item.target)
    );
    if (kept.length === 0) return null;
    to = kept as PipelineYamlEdge["to"];
  } else if (typeof edge.to === "string" && exists(edge.to)) {
    to = edge.to;
  } else {
    return null;
  }
  const targets = edgeTargets({ ...edge, to }).map((t) => t.target);
  const keptSources = sources.filter((source) => targets.some((target) => canvas.has(pairKey(source, target))));
  if (keptSources.length === 0) return null;
  return { ...clone(edge), from: Array.isArray(edge.from) ? keptSources : keptSources[0], to: clone(to) };
};

/**
 * Build the YAML `edges` list from the canvas connections. The original definitions are kept
 * verbatim while the connections are unchanged; after canvas edits, advanced definitions
 * (conditions, wait strategies, extra keys) are kept for the connections that still exist and the
 * remaining connections are grouped into sequential, parallel and join edges.
 */
const buildEdges = (
  canvasEdges: Edge[],
  baseEdges: PipelineYamlEdge[] | null,
  basePairs: Pair[]
): { edges: PipelineYamlEdge[]; unchanged: boolean } => {
  const canvasPairs: Pair[] = [];
  const canvas = new Set<string>();
  canvasEdges.forEach(({ source, target }) => {
    const key = pairKey(source, target);
    if (!canvas.has(key)) {
      canvas.add(key);
      canvasPairs.push({ source, target });
    }
  });

  const base = new Set(basePairs.map(({ source, target }) => pairKey(source, target)));
  const unchanged = base.size === canvas.size && [...canvas].every((key) => base.has(key));
  if (unchanged && baseEdges) {
    return { edges: clone(baseEdges), unchanged };
  }

  const result: PipelineYamlEdge[] = [];
  const consumed = new Set<string>();
  (baseEdges ?? []).forEach((edge) => {
    if (isPlainEdge(edge)) return;
    const kept = shrinkEdge(edge, canvas);
    if (!kept) return;
    edgePairs(kept).forEach(({ source, target }) => consumed.add(pairKey(source, target)));
    result.push(kept);
  });
  result.push(...groupPairs(canvasPairs.filter(({ source, target }) => !consumed.has(pairKey(source, target)))));
  return { edges: result, unchanged };
};

/** Drop settings left unset (undefined, null or empty) so the executor's own defaults apply. */
export const cleanSettings = (settings: Record<string, unknown> | undefined): Record<string, unknown> => {
  const result: Record<string, unknown> = {};
  Object.entries(settings ?? {}).forEach(([key, value]) => {
    if (value === undefined || value === null || value === "") return;
    result[key] = value;
  });
  return result;
};

const nodeToExecutor = (node: PipelineNode): PipelineYamlExecutor => {
  const config: ExecutorNodeConfig = node.data.config ?? {};
  const settings = cleanSettings(config.settings);
  const description = config.description?.trim();

  const executor: PipelineYamlExecutor = {
    id: node.id,
    name: config.name || node.data.label || node.data.executor?.name || "Unnamed",
    type: node.data.executor?.id || "unknown",
    position: {
      x: Math.round(node.position.x),
      y: Math.round(node.position.y),
    },
    ...(description ? { description } : {}),
    ...(Object.keys(settings).length > 0 ? { settings } : {}),
    ...clone(config.extra ?? {}),
  };

  // Sub-pipeline nodes reference a saved pipeline
  const selectedPipelineId = node.data.selectedPipelineId || config.selectedPipelineId;
  if (node.type === "subpipeline" && selectedPipelineId) {
    executor.settings = {
      ...(executor.settings || {}),
      pipeline_id: selectedPipelineId,
      pipeline: node.data.selectedPipelineName || config.selectedPipelineName || "Unknown Pipeline",
    };
  }

  return executor;
};

/**
 * Convert canvas nodes and edges to pipeline YAML. When `base` is given (the YAML the canvas was
 * built from), every key the canvas doesn't model is preserved.
 */
export function nodesToYaml(
  nodes: PipelineNode[],
  edges: Edge[],
  pipelineName?: string,
  pipelineDescription?: string,
  base?: PipelineYamlBase | null
): string {
  const nodeIds = new Set(nodes.map((node) => node.id));
  const visibleEdges = edges.filter((edge) => nodeIds.has(edge.source) && nodeIds.has(edge.target));

  const document: YamlObject = base ? clone(base.document) : {};
  const location: DefinitionLocation = base?.location ?? { kind: "pipeline" };
  const baseDefinition: YamlObject = base ? clone(getDefinition(base)) : {};

  const baseEdges = Array.isArray(baseDefinition.edges) ? (baseDefinition.edges as PipelineYamlEdge[]) : null;
  const hasSequence = Array.isArray(baseDefinition.execution_sequence);
  const basePairs = !base ? [] : baseEdges ? baseEdges.flatMap(edgePairs) : sequencePairs(baseDefinition.execution_sequence);
  const { edges: yamlEdges, unchanged } = buildEdges(visibleEdges, baseEdges, basePairs);

  // name and description lead for new documents; existing documents keep their key order
  const definition: YamlObject = { name: undefined, description: undefined, ...baseDefinition };
  definition.name = pipelineName || (baseDefinition.name as string) || "Untitled Pipeline";
  definition.description = pipelineDescription ?? (baseDefinition.description as string) ?? "";
  definition.executors = nodes.map(nodeToExecutor);
  if (hasSequence) {
    definition.execution_sequence = asList(baseDefinition.execution_sequence).filter((id) => nodeIds.has(id));
  }
  // A pipeline defined only by execution_sequence keeps that form until its connections change
  if (baseEdges || !hasSequence || !unchanged) {
    definition.edges = yamlEdges;
  }

  if (location.kind === "pipeline") {
    document.pipeline = definition;
  } else if (location.kind === "pipelines") {
    const pipelines = [...(document.pipelines as unknown[])];
    pipelines[location.index] = definition;
    document.pipelines = pipelines;
  } else {
    Object.keys(document).forEach((key) => delete document[key]);
    Object.assign(document, definition);
  }

  return dump(document, { indent: 2, lineWidth: 120, noRefs: true });
}

/** Canvas node type for an executor. */
export const getNodeType = (executor?: Pick<ExecutorWithUI, "id" | "category"> | null): string => {
  if (executor?.category === "pipeline") return "subpipeline";
  if (executor?.category === "control_flow" || executor?.id === "for_each_content") return "foreachcontent";
  return "executor";
};

/** Create a canvas edge with the builder's standard styling (dashed and labelled when conditional). */
export const makeCanvasEdge = (source: string, target: string, index: number, condition?: string): Edge => ({
  id: `${source}-${target}-${index}`,
  source,
  target,
  type: "default",
  animated: true,
  markerEnd: { type: MarkerType.ArrowClosed },
  style: condition ? CONDITIONAL_EDGE_STYLE : EDGE_STYLE,
  ...(condition
    ? {
        label: condition.length > 40 ? `${condition.slice(0, 40)}…` : condition,
        data: { condition } satisfies PipelineEdgeData,
        labelStyle: { fontSize: 10 },
      }
    : {}),
});

const LAYOUT_X_GAP = 300;
const LAYOUT_Y_GAP = 170;
const LAYOUT_ORIGIN = { x: 250, y: 50 };

/**
 * Layered top-to-bottom layout (longest path from the roots), used for executors without a position.
 */
export function layoutNodes(ids: string[], pairs: Pair[]): Record<string, { x: number; y: number }> {
  const idSet = new Set(ids);
  const incoming = new Map<string, string[]>();
  pairs.forEach(({ source, target }) => {
    if (!idSet.has(source) || !idSet.has(target) || source === target) return;
    incoming.set(target, [...(incoming.get(target) ?? []), source]);
  });

  const layer = new Map<string, number>();
  const visiting = new Set<string>();
  const depth = (id: string): number => {
    if (layer.has(id)) return layer.get(id)!;
    if (visiting.has(id)) return 0; // cycle guard
    visiting.add(id);
    const parents = incoming.get(id) ?? [];
    const value = parents.length ? Math.max(...parents.map(depth)) + 1 : 0;
    visiting.delete(id);
    layer.set(id, value);
    return value;
  };
  ids.forEach(depth);

  const byLayer = new Map<number, string[]>();
  ids.forEach((id) => {
    const l = layer.get(id) ?? 0;
    byLayer.set(l, [...(byLayer.get(l) ?? []), id]);
  });

  const positions: Record<string, { x: number; y: number }> = {};
  byLayer.forEach((members, l) => {
    members.forEach((id, i) => {
      positions[id] = {
        x: LAYOUT_ORIGIN.x + (i - (members.length - 1) / 2) * LAYOUT_X_GAP,
        y: LAYOUT_ORIGIN.y + l * LAYOUT_Y_GAP,
      };
    });
  });
  return positions;
}

const isPosition = (value: unknown): value is { x: number; y: number } =>
  isObject(value) && typeof value.x === "number" && typeof value.y === "number";

/**
 * Convert a pipeline YAML document to canvas nodes and edges.
 *
 * @param preferredName for `pipelines:` lists, the entry to show (the saved pipeline's name)
 * @param fallbackPositions positions for executors without one in the YAML (e.g. stored UI nodes)
 */
export function yamlToNodes(
  yamlString: string,
  executorTypes: ExecutorWithUI[],
  preferredName?: string,
  fallbackPositions?: Record<string, { x: number; y: number }>
): {
  nodes: PipelineNode[];
  edges: Edge[];
  pipelineName: string;
  pipelineDescription: string;
  base: PipelineYamlBase;
} {
  try {
    const parsed = load(yamlString);
    if (!isObject(parsed)) {
      throw new Error("Invalid pipeline YAML: the document must be a mapping");
    }
    const base: PipelineYamlBase = { document: parsed, location: locateDefinition(parsed, preferredName) };
    const definition = getDefinition(base);
    if (!isObject(definition) || !Array.isArray(definition.executors)) {
      throw new Error("Invalid pipeline YAML: missing 'pipeline.executors'");
    }

    const executors = (definition.executors as unknown[]).filter(
      (e): e is PipelineYamlExecutor => isObject(e) && typeof e.id === "string" && typeof e.type === "string"
    );
    if (executors.length !== (definition.executors as unknown[]).length) {
      throw new Error("Invalid pipeline YAML: every executor needs an 'id' and a 'type'");
    }

    const pairs: (Pair & { condition?: string })[] = Array.isArray(definition.edges)
      ? (definition.edges as unknown[]).filter((e): e is PipelineYamlEdge => isObject(e)).flatMap(edgePairs)
      : sequencePairs(definition.execution_sequence);

    const ids = executors.map((executor) => executor.id);
    const layout = layoutNodes(ids, pairs);

    const nodes: PipelineNode[] = executors.map((executor) => {
      const executorType = executorTypes.find((et) => et.id === executor.type);
      const isSubPipeline = executorType?.category === "pipeline";
      const rawSettings = isObject(executor.settings) ? executor.settings : {};
      // Saved-pipeline references of sub-pipeline nodes are edited through the node, not as settings
      const { pipeline_id: pipelineId, pipeline: pipelineName, ...otherSettings } = rawSettings;
      const extra: Record<string, unknown> = {};
      Object.entries(executor).forEach(([key, value]) => {
        if (!EXECUTOR_KNOWN_KEYS.has(key)) extra[key] = value;
      });
      const name = typeof executor.name === "string" && executor.name ? executor.name : executor.id;
      const description = typeof executor.description === "string" ? executor.description : "";

      const data: PipelineNodeData = {
        label: name,
        executor:
          executorType ||
          ({
            id: executor.type,
            name: executor.type,
            type: executor.type,
            category: "unknown",
            color: "bg-gray-500",
            icon: null,
            description,
          } as ExecutorWithUI),
        config: {
          name,
          description,
          settings: isSubPipeline ? otherSettings : { ...rawSettings },
          ...(Object.keys(extra).length > 0 ? { extra } : {}),
        },
      };

      if (isSubPipeline && typeof pipelineId === "string") {
        const selectedName = typeof pipelineName === "string" ? pipelineName : undefined;
        data.selectedPipelineId = pipelineId;
        data.selectedPipelineName = selectedName;
        data.config = { ...data.config, selectedPipelineId: pipelineId, selectedPipelineName: selectedName };
      }

      return {
        id: executor.id,
        type: getNodeType(executorType),
        position: isPosition(executor.position)
          ? executor.position
          : fallbackPositions?.[executor.id] ?? layout[executor.id] ?? { x: 0, y: 0 },
        data,
      };
    });

    const idSet = new Set(ids);
    const seen = new Set<string>();
    const edges: Edge[] = [];
    pairs.forEach(({ source, target, condition }) => {
      const key = pairKey(source, target);
      if (seen.has(key) || !idSet.has(source) || !idSet.has(target)) return;
      seen.add(key);
      edges.push(makeCanvasEdge(source, target, edges.length, condition));
    });

    return {
      nodes,
      edges,
      pipelineName: typeof definition.name === "string" && definition.name ? definition.name : "Untitled Pipeline",
      pipelineDescription: typeof definition.description === "string" ? definition.description : "",
      base,
    };
  } catch (error) {
    throw new Error(`Failed to parse YAML: ${error instanceof Error ? error.message : "Unknown error"}`, {
      cause: error,
    });
  }
}

/**
 * Validate YAML syntax without converting
 */
export function validateYaml(yamlString: string): {
  isValid: boolean;
  error?: string;
} {
  try {
    load(yamlString);
    return { isValid: true };
  } catch (error) {
    return {
      isValid: false,
      error: error instanceof Error ? error.message : "Invalid YAML syntax",
    };
  }
}
