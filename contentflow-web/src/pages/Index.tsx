import { lazy, Suspense } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { Loader2 } from "lucide-react";
import { Hero } from "@/components/Hero";
import { PipelineBuilder } from "@/components/PipelineBuilder";
import { Vaults } from "@/pages/Vaults";
import { Footer } from "@/components/Footer";
import { AppNavBar, type AppView } from "@/components/AppNavBar";

// Sample-data preview, loaded only when opened
const KnowledgeGraph = lazy(() =>
  import("@/components/KnowledgeGraph").then((module) => ({ default: module.KnowledgeGraph }))
);

const VIEWS: AppView[] = ["home", "pipeline", "graph", "vaults"];

const Index = () => {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();
  const viewParam = searchParams.get("view") as AppView | null;
  const activeView: AppView = viewParam && VIEWS.includes(viewParam) ? viewParam : "home";

  return (
    <div className="min-h-screen bg-background pb-12">
      <AppNavBar />

      <main className="pt-20">
        {activeView === "home" && <Hero onGetStarted={() => navigate("/?view=pipeline")} />}
        {activeView === "pipeline" && <PipelineBuilder />}
        {activeView === "graph" && (
          <Suspense
            fallback={
              <div className="flex justify-center py-16">
                <Loader2 className="w-8 h-8 animate-spin text-muted-foreground" />
              </div>
            }
          >
            <KnowledgeGraph />
          </Suspense>
        )}
        {activeView === "vaults" && <Vaults />}
      </main>

      <Footer />
    </div>
  );
};

export default Index;
