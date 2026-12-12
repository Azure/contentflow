import { useState, useCallback, useEffect, lazy, Suspense } from "react";
import {
  ReactFlow,
  type Edge,
  Controls,
  Background,
  useNodesState,
  useEdgesState,
  addEdge,
  type Connection,
  MarkerType,
  BackgroundVariant,
  type ReactFlowInstance,
  type NodeChangeset,
} from "@xyflow/react";
import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import {
  HoverCard,
  HoverCardContent,
  HoverCardTrigger,
} from "@/components/ui/hover-card";
import {
  AlertDialog,
  AlertDialogAction,
  AlertDialogCancel,
  AlertDialogContent,
  AlertDialogDescription,
  AlertDialogFooter,
  AlertDialogHeader,
  AlertDialogTitle,
} from "@/components/ui/alert-dialog";
import { 
  Plus, Play, ChevronDown, ChevronRight,
  Film, Wand2, Network, FolderInput, Save, Brain, GitBranch, FileText, Search,
  FileUp, FilePlus, Code, Layout, Loader2, Clock,
  Settings, Repeat,
  BookOpen, ShieldCheck
} from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { useCurrentUser } from "@/hooks/useCurrentUser";
import { toast } from "sonner";
import { ExecutorNode } from "@/components/pipeline/ExecutorNode";
import { SubPipelineNode } from "@/components/pipeline/SubPipelineNode";
import { ForEachContentNode } from "@/components/pipeline/ForEachContentNode";
import { ExecutorConfigDialog } from "@/components/pipeline/ExecutorConfigDialog";
import { PipelineSaveDialog, PipelineSaveDialogDataProps } from "@/components/pipeline/PipelineSaveDialog";
import { LoadPipelinesDialog } from "@/components/pipeline/LoadPipelinesDialog";
import { PipelineExecutionStatus } from "@/components/pipeline/PipelineExecutionStatus";
import { PipelineExecutionsListDialog } from "@/components/pipeline/PipelineExecutionsListDialog";
import { ExecutePipelineDialog } from "@/components/pipeline/ExecutePipelineDialog";
import { ToggleGroup, ToggleGroupItem } from "@/components/ui/toggle-group";
import type {
  ExecutorNodeConfig,
  PipelineTemplate,
  Pipeline,
  PipelineNode,
  SavePipelineRequest,
  StoredPipelineNode,
} from "@/types/components";
import { getNodeType, makeCanvasEdge, nodesToYaml, yamlToNodes, type PipelineYamlBase } from "@/lib/pipelineYamlConverter";
import { getPipelines, savePipeline as savePipelineApi, deletePipeline as deletePipelineApi, getExecutionHistory, approvePipeline } from "@/lib/api/pipelinesApi";
import { getExecutors } from "@/lib/api/executorsApi";
import { getErrorMessage } from "@/lib/api/apiClient";
import { ExecutorWithUI, enrichExecutorsWithUI } from "@/lib/executorUiMapper";
import { pipelineTemplates } from "@/data/pipelineTemplates";

// Monaco is large: load the YAML editor only when the YAML view is opened
const PipelineYamlEditor = lazy(() =>
  import("@/components/pipeline/PipelineYamlEditor").then((module) => ({ default: module.PipelineYamlEditor }))
);


const nodeTypes = {
  executor: ExecutorNode,
  subpipeline: SubPipelineNode,
  foreachcontent: ForEachContentNode,
};

export const PipelineBuilder = () => {
  const [nodes, setNodes, onNodesChange] = useNodesState<PipelineNode>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [selectedExecutor, setSelectedExecutor] = useState<ExecutorWithUI | null>(null);
  const [configDialogOpen, setConfigDialogOpen] = useState(false);
  const [selectedNode, setSelectedNode] = useState<PipelineNode | null>(null);
  const [selectedEdges, setSelectedEdges] = useState<string[]>([]);
  const [searchQuery, setSearchQuery] = useState("");
  const [expandedCategories, setExpandedCategories] = useState<Record<string, boolean>>({});
  const [showAllInCategory, setShowAllInCategory] = useState<Record<string, boolean>>({});
  const [executorTypes, setExecutorTypes] = useState<ExecutorWithUI[]>([]);
  const [isLoadingExecutors, setIsLoadingExecutors] = useState(true);
  // Name and description of a pipeline that isn't saved yet (template or applied YAML)
  const [draft, setDraft] = useState<{ name: string; description: string } | null>(null);
  // The YAML document the canvas was built from (keeps everything the canvas cannot model)
  const [yamlBase, setYamlBase] = useState<PipelineYamlBase | null>(null);

  // Pipeline management state
  const [currentPipeline, setCurrentPipeline] = useState<Pipeline | null>(null);
  const [loadedPipelines, setLoadedPipelines] = useState<Pipeline[]>([]);
  const [saveDialogOpen, setSaveDialogOpen] = useState(false);
  const [loadDialogOpen, setLoadDialogOpen] = useState(false);
  const [hasUnsavedChanges, setHasUnsavedChanges] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  
  // YAML view state
  const [viewMode, setViewMode] = useState<"canvas" | "yaml">("canvas");
  const [yamlContent, setYamlContent] = useState<string>("");
  const [yamlHasChanges, setYamlHasChanges] = useState(false);
  
  // Execution state
  const [executionId, setExecutionId] = useState<string | null>(null);
  const [executeDialogOpen, setExecuteDialogOpen] = useState(false);
  const [isApproving, setIsApproving] = useState(false);
  const { user, hasRole, isBlockedBySeparationOfDuties } = useCurrentUser();
  const authoringEnabled = user?.features.pipeline_authoring ?? true;
  const canAuthor = hasRole("ContentFlow.Author") && authoringEnabled;
  const canExecute = hasRole("ContentFlow.Operator");
  const canApprove = hasRole("ContentFlow.Approver") && authoringEnabled;
  const canDelete = hasRole("ContentFlow.Admin") && authoringEnabled;
  const approvalRequired = user?.features.pipeline_approval_required ?? true;
  const isCurrentRevisionApproved =
    !!currentPipeline?.approved_revision && currentPipeline.approved_revision === currentPipeline.revision;
  const hasApprovedRevision = !!currentPipeline?.approved_revision;
  const approvalBlockedBySoD = isBlockedBySeparationOfDuties(currentPipeline);
  const [executionsDialogOpen, setExecutionsDialogOpen] = useState(false);
  const [hasExecutions, setHasExecutions] = useState(false);
  
  // Confirmation dialog state
  const [confirmDialogOpen, setConfirmDialogOpen] = useState(false);
  const [confirmDialogConfig, setConfirmDialogConfig] = useState<{
    title: string;
    description: string;
    onConfirm: () => void;
  }>({ title: "", description: "", onConfirm: () => {} });

  // Load executors from API
  useEffect(() => {
    const loadingToastId = toast.loading("Loading executors and pipelines...");
    
    const loadData = async () => {
      try {
        setIsLoadingExecutors(true);
        
        // Load both executors and pipelines in parallel
        const [executors] = await Promise.all([
          getExecutors(),
          loadSavedPipelines()
        ]);
        
        const enrichedExecutors = enrichExecutorsWithUI(executors);
        setExecutorTypes(enrichedExecutors);
        
        toast.dismiss(loadingToastId);
        toast.success("Loaded successfully");
      } catch (error) {
        console.error("Failed to load data:", error);
        toast.dismiss(loadingToastId);
        toast.error("Failed to load executors and pipelines");
      } finally {
        setIsLoadingExecutors(false);
      }
    };

    loadData();
  }, []);

  // Load template from localStorage if available, or pipeline from URL
  useEffect(() => {
    // Only load template after executors are loaded
    if (isLoadingExecutors || executorTypes.length === 0) {
      return;
    }
    
    const initializePipeline = async () => {
      // First load all saved pipelines
      const pipelines = loadedPipelines.length > 0 ? loadedPipelines : await loadSavedPipelines();
      
      // A template chosen on the Templates page (stored by id; templates ship with the web app)
      const templateId = localStorage.getItem("selectedTemplateId");
      if (templateId) {
        localStorage.removeItem("selectedTemplateId");
        const template = pipelineTemplates.find((t) => t.id === templateId);
        if (template) {
          try {
            loadTemplate(template);
            toast.success(`Loaded template: ${template.name}`);
            return;
          } catch (error) {
            console.error("Failed to load template:", error);
            toast.error(`Failed to load template. ${getErrorMessage(error, "")}`);
          }
        }
      }
      
      // Check for pipeline ID in URL
      const urlParams = new URLSearchParams(window.location.search);
      const pipelineId = urlParams.get('pipeline');
      
      if (pipelineId && pipelines.length > 0) {
        const pipeline = pipelines.find(p => p.id === pipelineId);
        if (pipeline) {
          loadPipeline(pipeline);
        } else {
          console.warn(`Pipeline with ID ${pipelineId} not found`);
          // Clear invalid pipeline ID from URL
          const newUrl = new URL(window.location.href);
          newUrl.searchParams.delete('pipeline');
          window.history.replaceState({}, '', newUrl.toString());
        }
      }
    };
    
    initializePipeline();
  }, [executorTypes, isLoadingExecutors]);

  // Load saved pipelines from API
  const loadSavedPipelines = async () => {
    try {
      const pipelines = await getPipelines();
      setLoadedPipelines(pipelines);
      return pipelines;
    } catch (error) {
      console.error("Failed to load saved pipelines:", error);
      toast.error("Failed to load pipelines");
      return [];
    }
  };

  // // Track changes to mark as unsaved
  // useEffect(() => {
  //   if (nodes.length > 0 || edges.length > 0) {
  //     setHasUnsavedChanges(true);
  //   }
  // }, [nodes, edges]);

  // Update sub-pipeline nodes when saved pipelines change
  useEffect(() => {
    setNodes((nds) =>
      nds.map((node) =>
        node.type === "subpipeline"
          ? { ...node, data: { ...node.data, availablePipelines: loadedPipelines } }
          : node
      )
    );
  }, [loadedPipelines, setNodes]);

  // Sync canvas to YAML when switching to YAML view
  useEffect(() => {
    if (viewMode === "yaml") {
      const yaml = nodesToYaml(
        nodes,
        edges,
        currentPipeline?.name || draft?.name || "",
        currentPipeline?.description ?? draft?.description ?? "",
        yamlBase
      );
      setYamlContent(yaml);
      setYamlHasChanges(false);
    }
  }, [viewMode, nodes, edges, currentPipeline, draft, yamlBase]);

  /** Show a YAML definition on the canvas. */
  const applyDefinition = (
    yaml: string,
    preferredName?: string,
    fallbackPositions?: Record<string, { x: number; y: number }>
  ) => {
    const result = yamlToNodes(yaml, executorTypes, preferredName, fallbackPositions);
    setNodes(
      result.nodes.map((node) =>
        node.type === "subpipeline"
          ? {
              ...node,
              data: {
                ...node.data,
                selectedPipelineId: node.data.selectedPipelineId || "",
                selectedPipelineName: node.data.selectedPipelineName || "",
                availablePipelines: loadedPipelines,
              },
            }
          : node
      )
    );
    setEdges(result.edges);
    setSelectedEdges([]);
    setYamlBase(result.base);
    return result;
  };

  const loadTemplate = (template: PipelineTemplate) => {
    applyDefinition(template.yaml);
    setCurrentPipeline(null);
    setDraft({ name: template.name, description: template.description });
    setHasUnsavedChanges(true);
  };

  const onConnect = useCallback(
    (params: Connection) => {
      setEdges((eds) =>
        addEdge(
          {
            ...params,
            type: "default",
            animated: true,
            markerEnd: { type: MarkerType.ArrowClosed },
            style: { stroke: "hsl(var(--secondary))", strokeWidth: 2 },
          },
          eds
        )
      );
      
      setSelectedEdges([]);
      setHasUnsavedChanges(true);
    },
    [setEdges]
  );

  const addExecutorNode = (executor: ExecutorWithUI, config?: ExecutorNodeConfig) => {
    const nodeId = `${executor.id}-${Date.now()}`;
    const newNode: PipelineNode = {
      id: nodeId,
      type: getNodeType(executor),
      position: { x: Math.random() * 400 + 100, y: Math.random() * 300 + 100 },
      data: {
        label: config?.name || executor.name,
        executor: {
          ...executor,
          description: config?.description || executor.description,
        },
        config: config || {},
        ...(executor.category === "pipeline" && {
          selectedPipelineId: config?.selectedPipelineId || "",
          selectedPipelineName: config?.selectedPipelineName || "",
          availablePipelines: loadedPipelines,
        }),
      },
    };
    setNodes((nds) => [...nds, newNode]);
    setHasUnsavedChanges(true);
    toast.success(`Added ${executor.name}`);
  };

  const handleExecutorClick = (executor: ExecutorWithUI) => {
    setSelectedExecutor(executor);
    setSelectedNode(null); // Clear any previously selected node when adding new executor
    setConfigDialogOpen(true);
  };

  // Handle drag start for executors - only serialize essential data
  const handleExecutorDragStart = (e: React.DragEvent, executor: ExecutorWithUI) => {
    const executorData = {
      id: executor.id,
      name: executor.name,
      category: executor.category,
      description: executor.description,
    };
    e.dataTransfer.setData("application/reactflow", JSON.stringify(executorData));
    e.dataTransfer.effectAllowed = "move";
  };

  const handleConfigDialogOpenChange = (open: boolean) => {
    setConfigDialogOpen(open);
    if (!open) {
      // Clear selection when dialog is closed
      setSelectedNode(null);
      setSelectedExecutor(null);
    }
  };

  const handleConfigSave = (config: ExecutorNodeConfig) => {
    if (selectedExecutor) {
      if (selectedNode) {
        // Update existing node
        setNodes((nds) =>
          nds.map((node) =>
            node.id === selectedNode.id
              ? { 
                  ...node, 
                  data: { 
                    ...node.data, 
                    label: config.name,
                    executor: {
                      ...node.data.executor,
                      description: config.description || node.data.executor.description,
                    },
                    config,
                    ...(selectedExecutor.category === "pipeline" && {
                      selectedPipelineId: config.selectedPipelineId || "",
                      selectedPipelineName: config.selectedPipelineName || "",
                      availablePipelines: loadedPipelines,
                    }),
                  } 
                }
              : node
          )
        );
        toast.success("Executor updated");
      } else {
        // Add new node
        addExecutorNode(selectedExecutor, config);
      }
    }
    setConfigDialogOpen(false);
    setSelectedNode(null);
    setSelectedExecutor(null);
    setHasUnsavedChanges(true);
  };

  const handleNodeDoubleClick = useCallback((_event: React.MouseEvent, node: PipelineNode) => {
    setSelectedNode(node);
    setSelectedExecutor(node.data.executor);
    setConfigDialogOpen(true);
  }, []);

  // Node deletion (the node's × button or the Delete key) goes through React Flow
  const handleNodesDelete = useCallback((deleted: PipelineNode[]) => {
    if (deleted.length === 0) return;
    setHasUnsavedChanges(true);
    toast.success(deleted.length === 1 ? "Executor removed" : `${deleted.length} executors removed`);
  }, []);

  const handleEdgesDelete = useCallback(() => {
    setHasUnsavedChanges(true);
  }, []);

  const handleNodesChange = useCallback(
    (changes: NodeChangeset<PipelineNode>) => {
      const dragEnded = [...changes].some((change) => change.type === "position" && change.dragging === false);
      onNodesChange(changes);
      if (dragEnded) {
        setHasUnsavedChanges(true);
      }
    },
    [onNodesChange]
  );

  const handleEdgeClick = useCallback((_event: React.MouseEvent, edge: Edge) => {
    setSelectedEdges([edge.id]);
  }, []);

  const handlePaneClick = useCallback(() => {
    setSelectedEdges([]);
  }, []);

  const handleDeleteSelectedEdges = useCallback(() => {
    if (selectedEdges.length > 0) {
      setEdges((eds) => eds.filter((edge) => !selectedEdges.includes(edge.id)));
      setSelectedEdges([]);
      setHasUnsavedChanges(true);
      toast.success("Connection removed");
    }
  }, [selectedEdges, setEdges]);

  // Handle keyboard deletion
  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Delete" || event.key === "Backspace") {
        if (selectedEdges.length > 0 && document.activeElement?.tagName !== "INPUT" && document.activeElement?.tagName !== "TEXTAREA") {
          event.preventDefault();
          handleDeleteSelectedEdges();
        }
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [selectedEdges, handleDeleteSelectedEdges]);

  // Group executors by category
  const groupedExecutors = executorTypes.reduce((acc, executor) => {
    const category = executor.category.toLocaleLowerCase();
    if (!acc[category]) {
      acc[category] = [];
    }
    acc[category].push(executor);
    return acc;
  }, {} as Record<string, ExecutorWithUI[]>);

  // Filter executors based on search
  const filteredGroupedExecutors = Object.entries(groupedExecutors).reduce((acc, [category, executors]) => {
    const filtered = executors.filter(executor =>
      executor.name.toLowerCase().includes(searchQuery.toLowerCase()) ||
      executor.category.toLowerCase().includes(searchQuery.toLowerCase())
    );
    if (filtered.length > 0) {
      acc[category] = filtered;
    }
    return acc;
  }, {} as Record<string, ExecutorWithUI[]>);

  const toggleCategory = (category: string) => {
    setExpandedCategories(prev => ({ ...prev, [category]: !prev[category] }));
  };

  const toggleShowAll = (category: string) => {
    setShowAllInCategory(prev => ({ ...prev, [category]: !prev[category] }));
  };

  const getCategoryIcon = (category: string) => {
    
    const icons: Record<string, React.ReactNode> = {
      input: <FolderInput className="w-4 h-4" />,
      extract: <FileText className="w-4 h-4" />,
      media: <Film className="w-4 h-4" />,
      transform: <GitBranch className="w-4 h-4" />,
      analyse: <Brain className="w-4 h-4" />,
      enrichment: <Wand2 className="w-4 h-4" />,
      output: <Save className="w-4 h-4" />,
      pipeline: <Network className="w-4 h-4" />,
      utility: <Settings className="w-4 h-4" />,
      document_set: <BookOpen className="w-4 h-4" />,
      control_flow: <Repeat className="w-4 h-4" />,
    };
    return icons[category.toLocaleLowerCase()] || null;
  };

  const getCategoryLabel = (category: string) => {
    const labels: Record<string, string> = {
      input: "Input Sources",
      extract: "Content Extraction",
      media: "Media Processing",
      transform: "Transformation",
      analyse: "AI Analysis",
      enrichment: "Enrichment",
      output: "Output Destinations",
      pipeline: "Pipeline Control",
      utility: "Utility",
      document_set: "Document Sets",
      control_flow: "Control Flow",
    };
    return labels[category.toLocaleLowerCase()] || category;
  };

  // Pipeline management functions
  const createNewPipeline = () => {
    const clearPipeline = () => {
      setNodes([]);
      setEdges([]);
      setCurrentPipeline(null);
      setDraft(null);
      setYamlBase(null);
      setHasUnsavedChanges(false);
      
      // Clear pipeline ID from URL
      const newUrl = new URL(window.location.href);
      newUrl.searchParams.delete('pipeline');
      window.history.pushState({}, '', newUrl.toString());
      
      toast.success("New pipeline created");
    };
    
    if (hasUnsavedChanges && nodes.length > 0) {
      setConfirmDialogConfig({
        title: "Unsaved Changes",
        description: "You have unsaved changes. Create a new pipeline anyway?",
        onConfirm: clearPipeline,
      });
      setConfirmDialogOpen(true);
      return;
    }
    clearPipeline();
  };

  const savePipeline = async (data: PipelineSaveDialogDataProps) => {
    setIsSaving(true);
    try {
      const yaml = nodesToYaml(nodes, edges, data.name, data.description, yamlBase);
      
      // Persist the canvas layout (React Flow runtime fields and React elements are dropped)
      const serializableNodes: StoredPipelineNode[] = nodes.map((node) => ({
        id: node.id,
        type: node.type,
        position: node.position,
        data: {
          label: node.data.label,
          executor: node.data.executor ? {
            id: node.data.executor.id,
            type: node.data.executor.type,
            name: node.data.executor.name,
            color: node.data.executor.color,
            category: node.data.executor.category,
            description: node.data.executor.description,
          } : undefined,
          config: node.data.config,
          selectedPipelineId: node.data.selectedPipelineId,
          selectedPipelineName: node.data.selectedPipelineName,
        },
      }));

      const pipelineData: SavePipelineRequest = {
        id: currentPipeline?.id || undefined,
        name: data.name,
        description: data.description || "",
        yaml,
        nodes: serializableNodes,
        edges: edges.map(({ id, source, target, sourceHandle, targetHandle }) => ({
          id, source, target, sourceHandle, targetHandle,
        })),
        tags: data.tags,
        version: data.version,
        enabled: data.enabled,
        timeout: data.timeout,
      };

      const savedPipeline = await savePipelineApi(pipelineData);
      
      // Reload all pipelines to get updated list
      await loadSavedPipelines();
      
      setCurrentPipeline(savedPipeline);
      setYamlBase(yamlToNodes(savedPipeline.yaml || yaml, executorTypes, savedPipeline.name).base);
      setHasUnsavedChanges(false);
      
      // Update URL with pipeline ID if it's a new save
      if (!currentPipeline?.id) {
        const newUrl = new URL(window.location.href);
        newUrl.searchParams.set('pipeline', savedPipeline.id);
        window.history.pushState({}, '', newUrl.toString());
      }

      setDraft(null);
      
      toast.success(currentPipeline?.id ? "Pipeline updated" : "Pipeline saved");
    } catch (error) {
      console.error("Failed to save pipeline:", error);
      toast.error("Failed to save pipeline. " + getErrorMessage(error, ""));
    } finally {
      setIsSaving(false);
    }
  };

  const handleSavePipeline = () => {
    if (nodes.length === 0) {
      toast.error("Cannot save an empty pipeline");
      return;
    }
    setSaveDialogOpen(true);
  };

  const handleExecutePipeline = () => {
    if (!currentPipeline?.id) {
      toast.error("Please save the pipeline before executing");
      return;
    }
    setExecuteDialogOpen(true);
  };

  const handleApprovePipeline = async () => {
    if (!currentPipeline?.id || !currentPipeline.revision) return;
    try {
      setIsApproving(true);
      const approved = await approvePipeline(currentPipeline.id, currentPipeline.revision);
      setCurrentPipeline(approved);
      await loadSavedPipelines();
      toast.success(`Revision ${approved.approved_revision} approved for execution`);
    } catch (error) {
      toast.error(`Failed to approve pipeline. ${getErrorMessage(error, "")}`);
    } finally {
      setIsApproving(false);
    }
  };

  const checkPipelineExecutions = async () => {
    if (!currentPipeline?.id) {
      setHasExecutions(false);
      return;
    }
    
    try {
      const executions = await getExecutionHistory(currentPipeline.id, 1);
      setHasExecutions(executions.length > 0);
    } catch (error) {
      console.error("Failed to check executions:", error);
      setHasExecutions(false);
    }
  };

  const loadPipeline = (pipeline: Pipeline) => {
    // The YAML is the source of truth; stored UI nodes only provide positions it lacks
    const storedPositions: Record<string, { x: number; y: number }> = {};
    (pipeline.nodes ?? []).forEach((node) => {
      if (node?.id && node.position) storedPositions[node.id] = node.position;
    });
    let yamlDescription = "";
    try {
      yamlDescription = applyDefinition(pipeline.yaml, pipeline.name, storedPositions).pipelineDescription;
    } catch (error) {
      console.error("Failed to render pipeline YAML:", error);
      toast.error(`Pipeline '${pipeline.name}' has YAML the canvas cannot show. ${getErrorMessage(error, "")}`);
      setNodes([]);
      setEdges([]);
      setYamlBase(null);
    }
    // Pipelines created through the API may carry their description only in the YAML
    setCurrentPipeline(pipeline.description ? pipeline : { ...pipeline, description: yamlDescription });
    setDraft(null);
    setHasUnsavedChanges(false);
    
    // Update URL with pipeline ID
    const newUrl = new URL(window.location.href);
    newUrl.searchParams.set('pipeline', pipeline.id);
    window.history.pushState({}, '', newUrl.toString());
    
    toast.success(`Loaded: ${pipeline.name}`);
    // Check if this pipeline has executions
    checkPipelineExecutions();
  };

  // Check for executions when current pipeline changes
  useEffect(() => {
    checkPipelineExecutions();
  }, [currentPipeline?.id]);

  const deletePipeline = async (pipelineId: string) => {
    const clearPipeline = () => {
      setNodes([]);
      setEdges([]);
      setCurrentPipeline(null);
      setHasUnsavedChanges(false);
      setDraft(null);
      setYamlBase(null);
      
      // Clear pipeline ID from URL
      const newUrl = new URL(window.location.href);
      newUrl.searchParams.delete('pipeline');
      window.history.pushState({}, '', newUrl.toString());
    };
    
    try {
      await deletePipelineApi(pipelineId);
      
      // Reload pipelines after deletion
      await loadSavedPipelines();
      
      if (currentPipeline?.id === pipelineId) {
        setCurrentPipeline(null);
        clearPipeline();
      }
      
      toast.success("Pipeline deleted");
    } catch (error) {
      console.error("Failed to delete pipeline:", error);
      
      toast.error("Failed to delete pipeline. " + getErrorMessage(error, ""));
    }
  };

  // Handle YAML content changes
  const handleYamlChange = (newYaml: string) => {
    setYamlContent(newYaml);
    setYamlHasChanges(true);
    setHasUnsavedChanges(true);
  };

  // Apply YAML changes to canvas
  const handleApplyYaml = () => {
    try {
      const { pipelineName, pipelineDescription } = applyDefinition(yamlContent, currentPipeline?.name);
      setCurrentPipeline((prev) => (prev ? { ...prev, name: pipelineName, description: pipelineDescription } : prev));
      if (!currentPipeline) {
        setDraft({ name: pipelineName, description: pipelineDescription });
      }
      setYamlHasChanges(false);
      setHasUnsavedChanges(true);
      
      toast.success("Pipeline updated from YAML");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "Failed to parse YAML");
    }
  };

  const onReactFlowInitialized = useCallback((reactFlowInstance: ReactFlowInstance<PipelineNode, Edge>) => {
    reactFlowInstance.fitView();
  }, []);

  return (
    <>
      <div className="container mx-auto px-6 py-12">
        <div className="mb-8">
          <div className="flex items-center justify-between">
            <div>
              <h1 className="font-display text-4xl font-bold mb-2 text-foreground">
                {currentPipeline?.name || draft?.name || "Pipeline Builder"}
              </h1>
              <p className="text-muted-foreground">
                {currentPipeline?.description || draft?.description || "Design complex processing pipelines with sub-pipelines."}
              </p>
              {currentPipeline?.id && (
                <div className="flex items-center gap-2 mt-2">
                  <Badge variant="outline">Revision {currentPipeline.revision ?? 1}</Badge>
                  {isCurrentRevisionApproved ? (
                    <Badge className="bg-green-600 hover:bg-green-600">Approved</Badge>
                  ) : (
                    <Badge variant="secondary">
                      Draft{hasApprovedRevision ? ` (revision ${currentPipeline.approved_revision} approved)` : ""}
                    </Badge>
                  )}
                </div>
              )}
            </div>
            
            {/* Pipeline Action Buttons */}
            <div className="flex gap-2">
              <Button
                variant="outline"
                onClick={createNewPipeline}
                className="gap-2"
              >
                <FilePlus className="w-4 h-4" />
                New Pipeline
              </Button>
              <Button
                variant="outline"
                onClick={() => setLoadDialogOpen(true)}
                className="gap-2"
              >
                <FileUp className="w-4 h-4" />
                Load Pipeline
              </Button>
              <Button
                variant="outline"
                onClick={handleSavePipeline}
                disabled={isSaving || !canAuthor}
                title={canAuthor ? undefined : "Requires the ContentFlow.Author role"}
                className="gap-2"
              >
                {isSaving ? (
                  <Loader2 className="w-4 h-4 animate-spin" />
                ) : (
                  <Save className="w-4 h-4" />
                )}
                {hasUnsavedChanges ? "*" : ""} Save Pipeline
              </Button>
              <div className="flex gap-2">
                {canApprove && currentPipeline?.id && !isCurrentRevisionApproved && (
                  <Button
                    variant="outline"
                    onClick={handleApprovePipeline}
                    disabled={isApproving || hasUnsavedChanges || approvalBlockedBySoD}
                    title={
                      approvalBlockedBySoD
                        ? `Separation of duties: you authored revision ${currentPipeline.revision ?? 1}, so another approver must approve it`
                        : hasUnsavedChanges
                          ? "Save the pipeline before approving"
                          : "Approve this revision for execution"
                    }
                    className="gap-2"
                  >
                    {isApproving ? <Loader2 className="w-4 h-4 animate-spin" /> : <ShieldCheck className="w-4 h-4" />}
                    Approve
                  </Button>
                )}
                <Button
                  onClick={handleExecutePipeline}
                  disabled={!currentPipeline?.id || !canExecute || currentPipeline?.enabled === false || (approvalRequired && !hasApprovedRevision)}
                  title={
                    !canExecute ? "Requires the ContentFlow.Operator role"
                      : !currentPipeline?.id ? "Save the pipeline first"
                      : currentPipeline.enabled === false ? "The pipeline is disabled"
                      : approvalRequired && !hasApprovedRevision ? "An approved revision is required"
                      : undefined
                  }
                  className="gap-2"
                >
                  <Play className="w-4 h-4" />
                  Execute
                </Button>
                <Button
                  variant="outline"
                  onClick={() => setExecutionsDialogOpen(true)}
                  disabled={!currentPipeline?.id || !hasExecutions}
                  className="gap-2"
                >
                  <Clock className="w-4 h-4" />
                  View Executions
                </Button>
              </div>
            </div>
          </div>
        </div>

        <div className="grid lg:grid-cols-5 gap-6">
          {/* Executor Palette */}
          <Card className="p-6 lg:col-span-1 h-fit max-h-[700px] overflow-hidden flex flex-col">
            <h3 className="font-display text-lg font-bold mb-4 text-foreground">Executors</h3>
            
            {/* Search Box */}
            <div className="mb-4 relative">
              <Search className="w-4 h-4 absolute left-3 top-1/2 transform -translate-y-1/2 text-muted-foreground" />
              <Input
                placeholder="Search executors..."
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                className="pl-9"
              />
            </div>

            {/* Scrollable Executor List */}
            <div className="space-y-2 overflow-y-auto flex-1 pr-2">
              {isLoadingExecutors ? (
                <div className="flex items-center justify-center py-8">
                  <Loader2 className="w-6 h-6 animate-spin text-muted-foreground" />
                </div>
              ) : Object.entries(filteredGroupedExecutors).map(([category, executors]) => {
                const isExpanded = expandedCategories[category];
                const showAll = showAllInCategory[category];
                const displayExecutors = showAll ? executors : executors.slice(0, 2);
                const hasMore = executors.length > 2;

                return (
                  <Collapsible
                    key={category}
                    open={isExpanded}
                    onOpenChange={() => toggleCategory(category)}
                  >
                    <CollapsibleTrigger className="w-full">
                      <div className="flex items-center justify-between w-full px-1.5 py-1.5 hover:bg-accent rounded-lg transition-colors">
                        <div className="flex items-center gap-2">
                          <div className="text-muted-foreground">
                            {getCategoryIcon(category)}
                          </div>
                          <span 
                            className="text-xs font-semibold text-foreground text-left truncate flex-1"
                            title={getCategoryLabel(category)}
                          >
                            {getCategoryLabel(category)}
                          </span>
                        </div>
                        <div className="flex items-center gap-1.5">
                          <span className="text-xs text-muted-foreground bg-muted px-1.5 py-0.5 rounded">
                            {executors.length}
                          </span>
                          {isExpanded ? (
                            <ChevronDown className="w-3.5 h-3.5" />
                          ) : (
                            <ChevronRight className="w-3.5 h-3.5" />
                          )}
                        </div>
                      </div>
                    </CollapsibleTrigger>
                    
                    <CollapsibleContent className="mt-1 space-y-1">
                      {displayExecutors.map((executor) => (
                        <HoverCard key={executor.id} openDelay={300}>
                          <HoverCardTrigger asChild>
                            <Button
                              variant="outline"
                              className="w-full justify-start gap-2 h-auto py-1.5 px-2 hover:shadow-sm transition-all text-left cursor-grab active:cursor-grabbing"
                              onClick={() => handleExecutorClick(executor)}
                              draggable
                              onDragStart={(e) => handleExecutorDragStart(e, executor)}
                            >
                              <div className={`${executor.color} text-white p-1 rounded shrink-0`}>
                                {executor.icon}
                              </div>
                              <span className="text-[11px] font-medium flex-1 leading-tight truncate">
                                {executor.name}
                              </span>
                              <Plus className="w-3 h-3 shrink-0" />
                            </Button>
                          </HoverCardTrigger>
                          <HoverCardContent side="right" align="start" className="w-80">
                            <div className="flex gap-3">
                              <div className={`${executor.color} text-white p-2 rounded h-fit`}>
                                {executor.icon}
                              </div>
                              <div className="flex-1 space-y-1">
                                <h4 className="text-sm font-semibold">{executor.name}</h4>
                                <p className="text-xs text-muted-foreground capitalize">
                                  {executor.category}
                                </p>
                                {executor.description && (
                                  <p className="text-xs text-muted-foreground leading-relaxed pt-1">
                                    {executor.description}
                                  </p>
                                )}
                              </div>
                            </div>
                          </HoverCardContent>
                        </HoverCard>
                      ))}
                      
                      {hasMore && !showAll && (
                        <Button
                          variant="ghost"
                          size="sm"
                          className="w-full text-[10px] text-muted-foreground hover:text-foreground py-1 h-auto"
                          onClick={(e) => {
                            e.stopPropagation();
                            toggleShowAll(category);
                          }}
                        >
                          View {executors.length - 2} more...
                        </Button>
                      )}
                      
                      {hasMore && showAll && (
                        <Button
                          variant="ghost"
                          size="sm"
                          className="w-full text-[10px] text-muted-foreground hover:text-foreground py-1 h-auto"
                          onClick={(e) => {
                            e.stopPropagation();
                            toggleShowAll(category);
                          }}
                        >
                          Show less
                        </Button>
                      )}
                    </CollapsibleContent>
                  </Collapsible>
                );
              })}

              {!isLoadingExecutors && Object.keys(filteredGroupedExecutors).length === 0 && (
                <div className="text-center py-8">
                  <p className="text-sm text-muted-foreground">No executors found</p>
                </div>
              )}
            </div>

          </Card>

          {/* ReactFlow Canvas / YAML Editor */}
          <Card className="lg:col-span-4 relative overflow-hidden" style={{ height: "700px" }}>
            {/* View Toggle */}
            <div className="absolute top-4 right-4 z-10">
              <ToggleGroup
                type="single"
                value={viewMode}
                onValueChange={(value) => value && setViewMode(value as "canvas" | "yaml")}
                className="bg-card border border-border rounded-lg shadow-lg"
              >
                <ToggleGroupItem value="canvas" aria-label="Canvas view" className="gap-2">
                  <Layout className="w-4 h-4" />
                  Canvas
                </ToggleGroupItem>
                <ToggleGroupItem value="yaml" aria-label="YAML view" className="gap-2">
                  <Code className="w-4 h-4" />
                  YAML
                </ToggleGroupItem>
              </ToggleGroup>
            </div>

            {viewMode === "canvas" ? (
              <>
                <div className="absolute inset-0">
                  <ReactFlow
                    nodes={nodes}
                    edges={edges.map(edge => ({
                      ...edge,
                      selected: selectedEdges.includes(edge.id),
                      style: {
                        ...edge.style,
                        stroke: selectedEdges.includes(edge.id) ? "hsl(var(--destructive))" : edge.style?.stroke,
                        strokeWidth: selectedEdges.includes(edge.id) ? 3 : edge.style?.strokeWidth || 2,
                      },
                    }))}
                    onNodesChange={handleNodesChange}
                    onEdgesChange={onEdgesChange}
                    onNodesDelete={handleNodesDelete}
                    onEdgesDelete={handleEdgesDelete}
                    onConnect={onConnect}
                    onNodeDoubleClick={handleNodeDoubleClick}
                    onEdgeClick={handleEdgeClick}
                    onPaneClick={handlePaneClick}
                    nodeTypes={nodeTypes}
                    defaultViewport={{ x: 0, y: 0, zoom: 0.8 }}
                    attributionPosition="bottom-left"
                    deleteKeyCode="Delete"
                    edgesFocusable={true}
                    onInit={onReactFlowInitialized}
                  >
                    <Background variant={BackgroundVariant.Dots} gap={16} size={1} color="hsl(var(--border))" />
                    <Controls className="bg-card border border-border rounded-lg shadow-lg" />
                  </ReactFlow>
                </div>

                {nodes.length === 0 && (
                  <div className="absolute inset-0 flex items-center justify-center pointer-events-none">
                    <div className="text-center">
                      <GitBranch className="w-12 h-12 text-muted-foreground mx-auto mb-3" />
                      <p className="text-muted-foreground">Click executors to add them to the canvas</p>
                      <p className="text-sm text-muted-foreground mt-2">Double-click nodes to configure</p>
                    </div>
                  </div>
                )}
              </>
            ) : (
              <div className="p-6 h-full">
                <Suspense
                  fallback={
                    <div className="flex h-full items-center justify-center">
                      <Loader2 className="w-6 h-6 animate-spin text-muted-foreground" />
                    </div>
                  }
                >
                  <PipelineYamlEditor
                    value={yamlContent}
                    onChange={handleYamlChange}
                    onApply={handleApplyYaml}
                    hasChanges={yamlHasChanges}
                  />
                </Suspense>
              </div>
            )}
          </Card>
        </div>
      </div>

      <ExecutorConfigDialog
        open={configDialogOpen}
        onOpenChange={handleConfigDialogOpenChange}
        executor={selectedExecutor}
        initialConfig={selectedNode?.data.config}
        onSave={handleConfigSave}
        availablePipelines={loadedPipelines}
      />

      <PipelineSaveDialog
        open={saveDialogOpen}
        onOpenChange={setSaveDialogOpen}
        onSave={savePipeline}
        pipeline={currentPipeline || undefined}
        defaultName={draft?.name}
        defaultDescription={draft?.description}
      />

      <LoadPipelinesDialog
        open={loadDialogOpen}
        onOpenChange={setLoadDialogOpen}
        pipelines={loadedPipelines}
        onLoad={loadPipeline}
        onDelete={deletePipeline}
        canDelete={canDelete}
      />

      {currentPipeline?.id && (
        <ExecutePipelineDialog
          open={executeDialogOpen}
          onOpenChange={setExecuteDialogOpen}
          pipeline={currentPipeline}
          approvalRequired={approvalRequired}
          hasUnsavedChanges={hasUnsavedChanges}
          onExecuted={(id) => {
            setExecutionId(id);
            setHasExecutions(true);
          }}
        />
      )}

      {executionId && (
        <PipelineExecutionStatus
          executionId={executionId}
          onClose={() => setExecutionId(null)}
        />
      )}

      {currentPipeline && (
        <PipelineExecutionsListDialog
          pipelineId={currentPipeline.id}
          pipelineName={currentPipeline.name}
          open={executionsDialogOpen}
          onOpenChange={setExecutionsDialogOpen}
        />
      )}

      <AlertDialog open={confirmDialogOpen} onOpenChange={setConfirmDialogOpen}>
        <AlertDialogContent>
          <AlertDialogHeader>
            <AlertDialogTitle>{confirmDialogConfig.title}</AlertDialogTitle>
            <AlertDialogDescription>
              {confirmDialogConfig.description}
            </AlertDialogDescription>
          </AlertDialogHeader>
          <AlertDialogFooter>
            <AlertDialogCancel>Cancel</AlertDialogCancel>
            <AlertDialogAction
              onClick={() => {
                confirmDialogConfig.onConfirm();
                setConfirmDialogOpen(false);
              }}
            >
              Continue
            </AlertDialogAction>
          </AlertDialogFooter>
        </AlertDialogContent>
      </AlertDialog>
    </>
  );
};