import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { AppRoutes } from "@/routes";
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
      <AppRoutes />
    </div>
  );
}
