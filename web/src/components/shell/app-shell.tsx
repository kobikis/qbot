import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { AppRoutes } from "@/routes";
import { AgentBanner } from "./agent-banner";
import { Sidebar } from "./sidebar";

/** The frame around every page once the Owner is signed in: the sidebar, then the page. */
export function AppShell({ onSignedOut }: { onSignedOut: () => void }) {
  async function signOut() {
    try {
      await api<undefined>("/api/auth/sign-out", { method: "POST" });
      showToast({ kind: "info", title: "Signed out" });
      onSignedOut();
    } catch (caught) {
      showToast({ kind: "error", title: "Couldn't sign out", description: problem(caught) });
    }
  }
  return (
    <div className="flex min-h-dvh flex-col md:flex-row">
      <Sidebar onSignOut={() => void signOut()} />
      <div className="flex min-w-0 flex-1 flex-col">
        <AgentBanner />
        <AppRoutes />
      </div>
    </div>
  );
}
