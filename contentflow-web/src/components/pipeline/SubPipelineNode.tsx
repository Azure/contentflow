import { Handle, Position, useReactFlow, type NodeProps } from "@xyflow/react";
import type { PipelineNode } from "@/types/components";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Workflow, ExternalLink, X } from "lucide-react";


export const SubPipelineNode = ({ id, data }: NodeProps<PipelineNode>) => {
  const { label, config, selectedPipelineId, availablePipelines } = data;
  const { deleteElements } = useReactFlow();

  // Find the selected pipeline
  const selectedPipeline = (availablePipelines ?? []).find((p) => p.id === selectedPipelineId);
  const selectedNodes = selectedPipeline?.nodes ?? [];
  const executorCount = selectedNodes.length;

  return (
    <Card className="shadow-lg hover:shadow-xl transition-all duration-300 border-2 border-secondary/30 min-w-[260px] relative group">
      <Handle 
        type="target" 
        position={Position.Top}
        id="target-top"
        className="w-3 h-3 bg-secondary!"
      />
      <Handle 
        type="target" 
        position={Position.Left}
        id="target-left"
        className="w-3 h-3 bg-secondary!"
      />
      
      {/* Delete Button */}
      <Button
        variant="ghost"
        size="icon"
        aria-label="Delete executor"
        title="Delete executor"
        className="absolute -top-2 -right-2 h-6 w-6 rounded-full bg-destructive/90 hover:bg-destructive text-white opacity-0 group-hover:opacity-100 transition-opacity z-10"
        onClick={(e) => {
          e.stopPropagation();
          deleteElements({ nodes: [{ id }] });
        }}
      >
        <X className="h-3 w-3" />
      </Button>
      
      <div className="p-4 bg-linear-to-br from-secondary/10 to-transparent">
        <div className="flex items-start gap-3 mb-3">
          <div className="bg-gradient-secondary text-white p-2.5 rounded-xl">
            <Workflow className="w-5 h-5" />
          </div>
          <div className="flex-1 min-w-0">
            <h4 className="font-semibold text-foreground text-sm truncate">{label}</h4>
            <div className="flex items-center gap-2 mt-1">
              <Badge className="text-xs bg-secondary/20 text-secondary hover:bg-secondary/30">
                Sub-Pipeline
              </Badge>
              {executorCount > 0 && (
                <Badge variant="outline" className="text-xs">
                  {executorCount} executor{executorCount !== 1 ? 's' : ''}
                </Badge>
              )}
            </div>
          </div>
        </div>
        
        {config?.description && (
          <p className="text-xs text-muted-foreground mb-3 line-clamp-2">
            {config.description}
          </p>
        )}

        {/* Selected Pipeline Display */}
        <div className="border border-border rounded-lg p-3 bg-background/30">
          {selectedPipeline ? (
            <div className="space-y-2">
              <div className="flex items-center gap-2">
                <ExternalLink className="w-3.5 h-3.5 text-secondary" />
                <p className="text-xs font-medium text-foreground">{selectedPipeline.name}</p>
              </div>
              {selectedPipeline.description && (
                <p className="text-[10px] text-muted-foreground line-clamp-2">
                  {selectedPipeline.description}
                </p>
              )}
              {executorCount > 0 && (
                <div className="flex flex-wrap gap-1 mt-2">
                  {selectedNodes.slice(0, 3).map((node) => (
                    <Badge key={node.id} variant="secondary" className="text-[10px] px-1.5 py-0.5">
                      {node.data?.label ?? node.id}
                    </Badge>
                  ))}
                  {executorCount > 3 && (
                    <Badge variant="outline" className="text-[10px] px-1.5 py-0.5">
                      +{executorCount - 3} more
                    </Badge>
                  )}
                </div>
              )}
            </div>
          ) : (
            <div className="text-center py-2">
              <Workflow className="w-4 h-4 text-muted-foreground mx-auto mb-1" />
              <p className="text-[10px] text-muted-foreground">No pipeline selected</p>
              <p className="text-[9px] text-muted-foreground mt-0.5">Double-click to select</p>
            </div>
          )}
        </div>
      </div>
      
      <Handle 
        type="source" 
        position={Position.Bottom}
        id="source-bottom"
        className="w-3 h-3 bg-secondary!"
      />
      <Handle 
        type="source" 
        position={Position.Right}
        id="source-right"
        className="w-3 h-3 bg-secondary!"
      />
    </Card>
  );
};

SubPipelineNode.displayName = "SubPipelineNode";