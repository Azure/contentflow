import { useLocation, useNavigate, useSearchParams } from "react-router-dom";
import { BookOpen, FolderOpen, Network } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { UserMenu } from "@/components/auth/UserMenu";
import { useCurrentUser } from "@/hooks/useCurrentUser";

export type AppView = "home" | "pipeline" | "graph" | "vaults";

/** Fixed top navigation shared by every page. */
export const AppNavBar = () => {
  const navigate = useNavigate();
  const location = useLocation();
  const [searchParams] = useSearchParams();
  const { user } = useCurrentUser();
  const vaultsEnabled = user?.features.vaults ?? true;

  const isTemplates = location.pathname === "/templates";
  const view = isTemplates ? null : ((searchParams.get("view") as AppView | null) ?? "home");

  return (
    <nav className="fixed top-0 w-full z-50 border-b border-border bg-background/80 backdrop-blur-lg">
      <div className="container mx-auto px-6 py-4 flex items-center justify-between">
        <button
          type="button"
          className="flex items-center gap-2"
          onClick={() => navigate("/?view=home")}
          aria-label="ContentFlow home"
        >
          <div className="w-8 h-8 rounded-lg bg-blue-100 flex items-center justify-center">
            <img src="/contentflow.svg" alt="" className="inline-block w-5 h-5" />
          </div>
          <span className="font-display text-xl font-bold text-foreground">ContentFlow</span>
        </button>
        <div className="flex items-center gap-4">
          <Button variant={view === "home" ? "default" : "ghost"} onClick={() => navigate("/?view=home")}>
            Home
          </Button>
          <Button variant={view === "pipeline" ? "default" : "ghost"} onClick={() => navigate("/?view=pipeline")}>
            Pipeline Builder
          </Button>
          {vaultsEnabled && (
            <Button
              variant={view === "vaults" ? "default" : "ghost"}
              onClick={() => navigate("/?view=vaults")}
              className="gap-2"
            >
              <FolderOpen className="w-4 h-4" />
              Vaults
            </Button>
          )}
          <Button
            variant={isTemplates ? "default" : "ghost"}
            onClick={() => navigate("/templates")}
            className="gap-2"
          >
            <BookOpen className="w-4 h-4" />
            Templates
          </Button>
          <Button
            variant={view === "graph" ? "default" : "ghost"}
            onClick={() => navigate("/?view=graph")}
            className="gap-2"
            title="Preview with sample data"
          >
            <Network className="w-4 h-4" />
            Knowledge Graph
            <Badge variant="outline" className="text-[10px] px-1.5 py-0">
              Preview
            </Badge>
          </Button>
          <UserMenu />
        </div>
      </div>
    </nav>
  );
};
