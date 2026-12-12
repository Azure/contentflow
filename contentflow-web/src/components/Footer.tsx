import { useState, useEffect } from "react";
import { Activity, RefreshCw, ChevronDown, ChevronRight } from "lucide-react";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Button } from "@/components/ui/button";
import {
  Collapsible,
  CollapsibleContent,
  CollapsibleTrigger,
} from "@/components/ui/collapsible";
import { getApiClientConfig, getHealthCheck } from "@/lib/api/systemApi";
import { ServiceStatus } from "@/lib/api/apiTypes";

// lucide-react 1.x no longer ships brand icons, so the GitHub mark is inlined.
const GithubIcon = ({ className }: { className?: string }) => (
  <svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true" className={className}>
    <path d="M12 .297c-6.63 0-12 5.373-12 12 0 5.303 3.438 9.8 8.205 11.385.6.113.82-.258.82-.577 0-.285-.01-1.04-.015-2.04-3.338.724-4.042-1.61-4.042-1.61C4.422 18.07 3.633 17.7 3.633 17.7c-1.087-.744.084-.729.084-.729 1.205.084 1.838 1.236 1.838 1.236 1.07 1.835 2.809 1.305 3.495.998.108-.776.417-1.305.76-1.605-2.665-.3-5.466-1.332-5.466-5.93 0-1.31.465-2.38 1.235-3.22-.135-.303-.54-1.523.105-3.176 0 0 1.005-.322 3.3 1.23.96-.267 1.98-.399 3-.405 1.02.006 2.04.138 3 .405 2.28-1.552 3.285-1.23 3.285-1.23.645 1.653.24 2.873.12 3.176.765.84 1.23 1.91 1.23 3.22 0 4.61-2.805 5.625-5.475 5.92.42.36.81 1.096.81 2.22 0 1.606-.015 2.896-.015 3.286 0 .315.21.69.825.57C20.565 22.092 24 17.592 24 12.297c0-6.627-5.373-12-12-12" />
  </svg>
);

interface ServiceHealthItemProps {
  name: string;
  status: "connected" | "degraded" | "offline";
  serviceStatus?: ServiceStatus;
  getStatusColor: (status: "connected" | "degraded" | "offline") => string;
}

const ApiHealthItem = ({ name, status, apiBaseUrl, getStatusColor }) => {
  const [isOpen, setIsOpen] = useState(false);

  return (
    <Collapsible open={isOpen} onOpenChange={setIsOpen} className="border rounded-lg">
      <div className="p-2">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 flex-1">
            <div
              className={`w-3 h-3 rounded-full ${getStatusColor(status)}`}
            />
            <span className="text-sm font-medium">API Service</span>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-sm text-muted-foreground capitalize">
              {status}
            </span>
            <CollapsibleTrigger asChild>
              <Button variant="ghost" size="sm" className="h-6 w-6 p-0">
                {isOpen ? (
                  <ChevronDown className="h-3 w-3" />
                ) : (
                  <ChevronRight className="h-3 w-3" />
                )}
              </Button>
            </CollapsibleTrigger>
          </div>
        </div>
        <CollapsibleContent className="pt-2">
          <div className="space-y-1 text-xs text-muted-foreground pl-5 border-t mt-2 pt-2">
            <div className="flex flex-col gap-1">
              <span className="font-medium">Base URL:</span>
              <span className="text-xs break-all">{apiBaseUrl}</span>
            </div>
          </div>
        </CollapsibleContent>
      </div>
    </Collapsible>
  );

};

const ServiceHealthItem = ({ name, status, serviceStatus, getStatusColor }: ServiceHealthItemProps) => {
  const [isOpen, setIsOpen] = useState(false);

  return (
    <Collapsible open={isOpen} onOpenChange={setIsOpen} className="border rounded-lg">
      <div className="p-2">
        <div className="flex items-center justify-between">
          <div className="flex items-center gap-2 flex-1">
            <div className={`w-3 h-3 rounded-full ${getStatusColor(status)}`} />
            <span className="text-sm font-medium">{name}</span>
          </div>
          <div className="flex items-center gap-2">
            <span className="text-sm text-muted-foreground capitalize">{status}</span>
            {serviceStatus && (
              <CollapsibleTrigger asChild>
                <Button variant="ghost" size="sm" className="h-6 w-6 p-0">
                  {isOpen ? (
                    <ChevronDown className="h-3 w-3" />
                  ) : (
                    <ChevronRight className="h-3 w-3" />
                  )}
                </Button>
              </CollapsibleTrigger>
            )}
          </div>
        </div>
        {serviceStatus && (
          <CollapsibleContent className="pt-2">
            <div className="space-y-1 text-xs text-muted-foreground pl-5 border-t mt-2 pt-2">
              {serviceStatus.name && (
                <div className="flex justify-between">
                  <span className="font-medium">Service:</span>
                  <span>{serviceStatus.name}</span>
                </div>
              )}
              {serviceStatus.endpoint !== undefined && (
                <div className="flex flex-col gap-1">
                  <span className="font-medium">Endpoint:</span>
                  <span className="text-xs wrap-break-word text-blue-700">{serviceStatus.endpoint}</span>
                </div>
              )}
              {serviceStatus.response_time_ms !== undefined && (
                <div className="flex justify-between">
                  <span className="font-medium">Response Time:</span>
                  <span>{serviceStatus.response_time_ms}ms</span>
                </div>
              )}
              {serviceStatus.message && (
                <div className="flex flex-col gap-1">
                  <span className="font-medium">Message:</span>
                  <span className="text-xs wrap-break-word">{serviceStatus.message}</span>
                </div>
              )}
              {serviceStatus.error && (
                <div className="flex flex-col gap-1">
                  <span className="font-medium text-red-500">Error:</span>
                  <span className="text-xs text-red-400 wrap-break-word">{serviceStatus.error}</span>
                </div>
              )}
              {serviceStatus.details && Object.keys(serviceStatus.details).length > 0 && (
                <div className="flex flex-col gap-1">
                  <span className="font-medium">Details:</span>
                  <textarea className="text-xs bg-muted p-1 rounded overflow-x-auto h-36 max-h-40" readOnly>
                    {JSON.stringify(serviceStatus.details, null, 2)}
                  </textarea>
                </div>
              )}
              {serviceStatus.last_checked && (
                <div className="flex justify-between">
                  <span className="font-medium">Last Checked:</span>
                  <span>{new Date(serviceStatus.last_checked).toLocaleTimeString()}</span>
                </div>
              )}
            </div>
          </CollapsibleContent>
        )}
      </div>
    </Collapsible>
  );
};

interface SystemHealth {
  api: "connected" | "offline";
  systemOverall: "connected" | "degraded" | "offline";
  appConfig: "connected" | "offline";
  cosmosDB: "connected" | "offline";
  blobStorage: "connected" | "offline";
  storageQueue: "connected" | "offline";
  worker?: "connected" | "offline";
  lastChecked: Date;
  serviceDetails: {
    appConfig?: ServiceStatus;
    cosmosDB?: ServiceStatus;
    blobStorage?: ServiceStatus;
    storageQueue?: ServiceStatus;
    worker?: ServiceStatus;
  };
}

export const Footer = () => {
  const [systemHealth, setSystemHealth] = useState<SystemHealth>({
    api: "offline",
    systemOverall: "offline",
    appConfig: "offline",
    cosmosDB: "offline",
    blobStorage: "offline",
    storageQueue: "offline",
    worker: "offline",
    lastChecked: new Date(),
    serviceDetails: {},
  });
  const [isRefreshing, setIsRefreshing] = useState(false);

  const checkHealth = async () => {
    setIsRefreshing(true);
    try {
      const healthData = await getHealthCheck();
      
      // If we got here, the API is at least reachable        
      setSystemHealth({
        api: "connected",
        systemOverall: healthData.status === "connected" ? "connected" : healthData.status === "degraded" ? "degraded" : "offline",
        appConfig: healthData.services.app_config?.status === "connected" ? "connected" : "offline",
        cosmosDB: healthData.services.cosmos_db?.status === "connected" ? "connected" : "offline",
        blobStorage: healthData.services.blob_storage?.status === "connected" ? "connected" : "offline",
        storageQueue: healthData.services.storage_queue?.status === "connected" ? "connected" : "offline",
        worker: healthData.services.worker?.status === "connected" ? "connected" : "offline",
        lastChecked: new Date(),
        serviceDetails: {
          appConfig: healthData.services.app_config,
          cosmosDB: healthData.services.cosmos_db,
          blobStorage: healthData.services.blob_storage,
          storageQueue: healthData.services.storage_queue,
          worker: healthData.services.worker,
        },
      });
    } catch (error) {
      setSystemHealth({
        api: "offline",
        systemOverall: "offline",
        appConfig: "offline",
        cosmosDB: "offline",
        blobStorage: "offline",
        storageQueue: "offline",
        worker: "offline",
        lastChecked: new Date(),
        serviceDetails: {},
      });
    } finally {
      setIsRefreshing(false);
    }
  };

  useEffect(() => {
    const initialCheckTimeout = setTimeout(checkHealth, 5000); // Wait 5 seconds, then check
    const interval = setInterval(checkHealth, 600000); // Check every 10 minutes

    return () => {
      clearTimeout(initialCheckTimeout);
      clearInterval(interval);
    };
  }, []);

  const getOverallStatus = (): "connected" | "degraded" | "offline" => {
    if (systemHealth.api === "offline") {
      return "offline";
    }
    return systemHealth.systemOverall;
  };

  const getStatusColor = (status: "connected" | "degraded" | "offline") => {
    switch (status) {
      case "connected":
        return "bg-green-500";
      case "degraded":
        return "bg-yellow-500";
      case "offline":
        return "bg-red-500";
    }
  };

  const getStatusText = (status: "connected" | "degraded" | "offline") => {
    switch (status) {
      case "connected":
        return "All systems operational";
      case "degraded":
        return "Some systems degraded";
      case "offline":
        return "Systems offline";
    }
  };

  const overallStatus = getOverallStatus();

  return (
    <footer className="fixed bottom-0 w-full border-t border-border bg-background/80 backdrop-blur-xs">
      <div className="container mx-auto px-6 py-2 flex items-center justify-between">
        <div className="flex items-center gap-4 text-xs text-muted-foreground">
          <a
            href="https://github.com/Azure/contentflow"
            target="_blank"
            rel="noopener noreferrer"
            className="flex items-center gap-1.5 hover:text-foreground transition-colors"
          >
            <GithubIcon className="w-3.5 h-3.5" />
            <span>GitHub</span>
          </a>

          <Dialog>
            <DialogTrigger asChild>
              <button className="flex items-center gap-1.5 hover:text-foreground transition-colors">
                <Activity className="w-3.5 h-3.5" />
                <span>System Health</span>
                <span
                  className={`w-2 h-2 rounded-full ${getStatusColor(overallStatus)} animate-pulse`}
                  title={getStatusText(overallStatus)}
                />
              </button>
            </DialogTrigger>
            <DialogContent className="sm:max-w-md">
              <DialogHeader>
                <div className="flex items-center justify-between">
                  <div>
                    <DialogTitle>System Health Status</DialogTitle>
                    <DialogDescription>
                      Current status of all ContentFlow services
                    </DialogDescription>
                  </div>
                  <Button
                    variant="ghost"
                    size="sm"
                    onClick={checkHealth}
                    disabled={isRefreshing}
                    className="h-8 w-8 p-0"
                  >
                    <RefreshCw className={`w-4 h-4 ${isRefreshing ? 'animate-spin' : ''}`} />
                  </Button>
                </div>
              </DialogHeader>
              <div className="space-y-3 py-4 px-4 overflow-scroll max-h-96">
                
                <ApiHealthItem
                  name="API Service"
                  status={systemHealth.api}
                  apiBaseUrl={getApiClientConfig().baseURL}
                  getStatusColor={getStatusColor}
                />
                

                <ServiceHealthItem
                  name="Cosmos DB"
                  status={systemHealth.cosmosDB}
                  serviceStatus={systemHealth.serviceDetails.cosmosDB}
                  getStatusColor={getStatusColor}
                />

                <ServiceHealthItem
                  name="App Config"
                  status={systemHealth.appConfig}
                  serviceStatus={systemHealth.serviceDetails.appConfig}
                  getStatusColor={getStatusColor}
                />

                <ServiceHealthItem
                  name="Blob Storage"
                  status={systemHealth.blobStorage}
                  serviceStatus={systemHealth.serviceDetails.blobStorage}
                  getStatusColor={getStatusColor}
                />

                <ServiceHealthItem
                  name="Storage Queue"
                  status={systemHealth.storageQueue}
                  serviceStatus={systemHealth.serviceDetails.storageQueue}
                  getStatusColor={getStatusColor}
                />

                <ServiceHealthItem
                  name="Worker Engine"
                  status={systemHealth.worker}
                  serviceStatus={systemHealth.serviceDetails.worker}
                  getStatusColor={getStatusColor}
                />

                <div className="pt-4 border-t border-border">
                  <div className="flex items-center justify-between text-xs text-muted-foreground">
                    <span>Last checked:</span>
                    <span>{systemHealth.lastChecked.toLocaleTimeString()}</span>
                  </div>
                </div>

                <div className="flex items-center justify-center gap-2 pt-2">
                  <div
                    className={`w-3 h-3 rounded-full ${getStatusColor(overallStatus)}`}
                  />
                  <span className="text-sm font-medium">{getStatusText(overallStatus)}</span>
                </div>
              </div>
            </DialogContent>
          </Dialog>
        </div>

        <div className="text-xs text-muted-foreground">
          ContentFlow
        </div>
      </div>
    </footer>
  );
};
