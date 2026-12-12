import { ReactNode } from "react";
import { AuthenticatedTemplate, MsalProvider, UnauthenticatedTemplate } from "@azure/msal-react";
import { LogIn, ShieldAlert } from "lucide-react";

import { Button } from "@/components/ui/button";
import { authEnabled, msalInstance, signIn } from "@/lib/auth/msal";

const Centered = ({ children }: { children: ReactNode }) => (
  <div className="min-h-screen flex items-center justify-center bg-background p-6">
    <div className="max-w-md w-full rounded-xl border border-border bg-card p-8 text-center shadow-sm">{children}</div>
  </div>
);

/**
 * Route guard for the whole application: every view requires a signed-in Microsoft Entra user
 * because every API call requires an access token.
 */
export function AuthGate({ children }: { children: ReactNode }) {
  if (!authEnabled) return <>{children}</>;

  if (!msalInstance) {
    return (
      <Centered>
        <ShieldAlert className="w-10 h-10 mx-auto mb-4 text-destructive" />
        <h1 className="font-display text-xl font-bold mb-2">Sign-in is not configured</h1>
        <p className="text-sm text-muted-foreground">
          This deployment is missing its Microsoft Entra settings (tenant, client and API scope).
        </p>
      </Centered>
    );
  }

  return (
    <MsalProvider instance={msalInstance}>
      <AuthenticatedTemplate>{children}</AuthenticatedTemplate>
      <UnauthenticatedTemplate>
        <Centered>
          <img src="/contentflow.svg" alt="ContentFlow" className="w-10 h-10 mx-auto mb-4" />
          <h1 className="font-display text-2xl font-bold mb-2">ContentFlow</h1>
          <p className="text-sm text-muted-foreground mb-6">Sign in with your organizational account to continue.</p>
          <Button onClick={() => signIn()} className="gap-2">
            <LogIn className="w-4 h-4" />
            Sign in
          </Button>
        </Centered>
      </UnauthenticatedTemplate>
    </MsalProvider>
  );
}
