import { useState, useEffect } from "react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Textarea } from "@/components/ui/textarea";
import { Switch } from "@/components/ui/switch";
import { Pipeline } from "@/types/components";

export interface PipelineSaveDialogDataProps {
  name: string;
  description: string;
  tags?: string[];
  version?: string;
  enabled?: boolean;
  timeout?: number;
}

interface PipelineSaveDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  onSave: (data: PipelineSaveDialogDataProps) => void;
  pipeline?: Pipeline;
  /** Pre-filled name and description for a pipeline that isn't saved yet (e.g. from a template). */
  defaultName?: string;
  defaultDescription?: string;
}

export const PipelineSaveDialog = ({
  open,
  onOpenChange,
  onSave,
  pipeline,
  defaultName,
  defaultDescription,
}: PipelineSaveDialogProps) => {
  const [name, setName] = useState(pipeline?.name || defaultName || "");
  const [description, setDescription] = useState(pipeline?.description || defaultDescription || "");
  const [tags, setTags] = useState<string>((pipeline?.tags || []).join(", "));
  const [version, setVersion] = useState(pipeline?.version || "");
  const [enabled, setEnabled] = useState(pipeline?.enabled ?? true);
  const [timeout, setTimeout] = useState((pipeline?.timeout ?? 600).toString());

  // Track previous open state to detect when dialog opens
  const [prevOpen, setPrevOpen] = useState(open);

  useEffect(() => {
    // Only reset form when dialog transitions from closed to open
    if (open && !prevOpen) {
      setName(pipeline?.name || defaultName || "");
      setDescription(pipeline?.description || defaultDescription || "");
      setTags((pipeline?.tags || []).join(", "));
      setVersion(pipeline?.version || "");
      setEnabled(pipeline?.enabled ?? true);
      setTimeout((pipeline?.timeout ?? 600).toString());
    }
    setPrevOpen(open);
  }, [open, pipeline, defaultName, defaultDescription]);

  const handleSave = () => {
    if (name.trim()) {
      const tagsArray = tags
        .split(",")
        .map((tag) => tag.trim())
        .filter((tag) => tag.length > 0);

      onSave({
        name: name.trim(),
        description: description.trim(),
        tags: tagsArray.length > 0 ? tagsArray : undefined,
        version: version.trim() || undefined,
        enabled,
        timeout: timeout ? parseInt(timeout, 10) : undefined,
      });
      onOpenChange(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="sm:max-w-[500px]">
        <DialogHeader>
          <DialogTitle>Save Pipeline</DialogTitle>
          <DialogDescription>
            Give your pipeline a name and description to save it for later use.
          </DialogDescription>
        </DialogHeader>

        <div className="grid gap-4 py-4">
          <div className="grid gap-2">
            <Label htmlFor="pipeline-name">Pipeline Name*</Label>
            <Input
              id="pipeline-name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="e.g., Video Transcription Pipeline"
              autoFocus
            />
          </div>

          <div className="grid gap-2">
            <Label htmlFor="pipeline-description">Description</Label>
            <Textarea
              id="pipeline-description"
              value={description}
              onChange={(e) => setDescription(e.target.value)}
              placeholder="Describe what this pipeline does..."
              rows={3}
            />
          </div>

          <div className="grid gap-2">
            <Label htmlFor="pipeline-tags">Tags</Label>
            <Input
              id="pipeline-tags"
              value={tags}
              onChange={(e) => setTags(e.target.value)}
              placeholder="e.g., extraction, pdf, ai (comma-separated)"
            />
          </div>

          <div className="grid grid-cols-2 gap-4">
            <div className="grid gap-2">
              <Label htmlFor="pipeline-version">Version label</Label>
              <Input
                id="pipeline-version"
                value={version}
                onChange={(e) => setVersion(e.target.value)}
                placeholder="e.g., 1.2.0"
                maxLength={50}
              />
              <p className="text-xs text-muted-foreground">
                Free text for your release notes. The revision number is assigned on save.
              </p>
            </div>

            <div className="grid gap-2">
              <Label htmlFor="pipeline-timeout">Timeout (s)</Label>
              <Input
                id="pipeline-timeout"
                type="number"
                min="1"
                max="86400"
                value={timeout}
                onChange={(e) => setTimeout(e.target.value)}
                placeholder="600"
              />
              <p className="text-xs text-muted-foreground">An execution running longer fails.</p>
            </div>
          </div>

          <div className="flex items-center justify-between">
            <div className="space-y-0.5">
              <Label htmlFor="pipeline-enabled">Enabled</Label>
              <div className="text-sm text-muted-foreground">
                Enable this pipeline for execution
              </div>
            </div>
            <Switch
              id="pipeline-enabled"
              checked={enabled}
              onCheckedChange={setEnabled}
            />
          </div>

        </div>

        <DialogFooter>
          <Button variant="outline" onClick={() => onOpenChange(false)}>
            Cancel
          </Button>
          <Button onClick={handleSave} disabled={!name.trim()}>
            Save Pipeline
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
};
