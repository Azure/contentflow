import { LogOut, UserCircle } from "lucide-react";

import { Button } from "@/components/ui/button";
import { useCurrentUser } from "@/hooks/useCurrentUser";
import { authEnabled, signOut } from "@/lib/auth/msal";

export function UserMenu() {
  const { user } = useCurrentUser();
  if (!authEnabled) return null;

  const roles = (user?.roles ?? []).map((role) => role.replace("ContentFlow.", "")).join(", ");
  return (
    <div className="flex items-center gap-2">
      <div className="hidden md:flex items-center gap-2 text-sm text-muted-foreground" title={roles || "No ContentFlow role assigned"}>
        <UserCircle className="w-4 h-4" />
        <span className="max-w-[180px] truncate">{user?.display_name ?? "Signed in"}</span>
        <span className="text-xs">({roles || "no role"})</span>
      </div>
      <Button variant="ghost" size="sm" onClick={() => signOut()} className="gap-1" aria-label="Sign out">
        <LogOut className="w-4 h-4" />
      </Button>
    </div>
  );
}
