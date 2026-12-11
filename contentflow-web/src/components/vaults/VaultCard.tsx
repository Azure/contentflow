import { Card } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Folder,
  Settings,
  Trash2,
  Eye,
  Upload,
} from "lucide-react";

import type { Vault } from "@/types/components";

interface VaultCardProps {
  vault: Vault;
  onView: (vaultId: string) => void;
  onEdit: (vaultId: string) => void;
  onDelete: (vaultId: string) => void;
  onUpload: (vaultId: string) => void;
  /** Role-based permissions of the signed-in user */
  canEdit: boolean;
  canDelete: boolean;
  canUpload: boolean;
}

export const VaultCard = ({
  vault,
  onView,
  onEdit,
  onDelete,
  onUpload,
  canEdit,
  canDelete,
  canUpload,
}: VaultCardProps) => {
  const formatDate = (date: Date) => {
    return new Intl.DateTimeFormat("en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
    }).format(date);
  };

  return (
    <Card className="p-6 hover:shadow-lg transition-shadow group">
      <div className="flex items-start justify-between mb-4">
        <div className="flex items-start gap-3">
          <div className="p-3 bg-gradient-primary rounded-lg">
            <Folder className="w-6 h-6 text-white" />
          </div>
          <div>
            <h3 className="text-xl font-semibold mb-1" title={vault.name}>{vault.name?.length > 18 ? vault.name.slice(0, 18) + "..." : vault.name}</h3>
            <h6 className="text-[0.625rem] text-muted-foreground mb-1">ID: {vault.id}</h6>
            {/* <p className="text-sm text-muted-foreground line-clamp-2">
              {vault.description}
            </p> */}
          </div>
        </div>
        <div className="flex items-center gap-1 opacity-0 group-hover:opacity-100 focus-within:opacity-100 transition-opacity">
          {canEdit && (
            <Button
              size="icon"
              variant="ghost"
              onClick={() => onEdit(vault.id)}
              title="Edit vault"
              aria-label={`Edit ${vault.name}`}
            >
              <Settings className="w-4 h-4" />
            </Button>
          )}
          {canDelete && (
            <Button
              size="icon"
              variant="ghost"
              onClick={() => onDelete(vault.id)}
              title="Delete vault"
              aria-label={`Delete ${vault.name}`}
            >
              <Trash2 className="w-4 h-4 text-destructive" />
            </Button>
          )}
        </div>
      </div>

      <div className="space-y-3 mb-4">
        <div className="flex items-center justify-between text-sm">
          <span className="text-muted-foreground">Pipeline:</span>
          <Badge variant="secondary" title={vault.pipeline_name}>{vault.pipeline_name?.length > 36 ? vault.pipeline_name.slice(0, 36) + "..." : vault.pipeline_name || "Unknown"}</Badge>
        </div>
        <div className="flex items-center justify-between text-sm">
          <span className="text-muted-foreground">Status:</span>
          <Badge variant={vault.enabled !== false ? "default" : "outline"}>
            {vault.enabled !== false ? "Enabled" : "Disabled"}
          </Badge>
        </div>
        <div className="flex items-center justify-between text-sm">
          <span className="text-muted-foreground">Last updated:</span>
          <span>{formatDate(new Date(vault.updated_at))}</span>
        </div>
      </div>

      {vault.tags && vault.tags.length > 0 && (
        <div className="flex flex-wrap gap-2 mb-4">
          {vault.tags.map((tag) => (
            <Badge key={tag} variant="outline" className="text-xs">
              {tag}
            </Badge>
          ))}
        </div>
      )}

      <div className="flex items-center gap-2 pt-4 border-t">
        <Button
          className="flex-1 gap-2"
          variant="default"
          onClick={() => onView(vault.id)}
        >
          <Eye className="w-4 h-4" />
          View Executions
        </Button>
        {canUpload && (
          <Button variant="outline" className="gap-2" onClick={() => onUpload(vault.id)} title="Upload documents to the vault's source">
            <Upload className="w-4 h-4" />
            Upload
          </Button>
        )}
      </div>
    </Card>
  );
};
