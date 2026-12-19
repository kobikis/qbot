import { useCallback, useEffect, useState } from "react";
import { api, SIGNED_OUT } from "@/lib/api";

/** Where the Owner's login stands, as GET /api/auth/state says. */
export interface AuthState {
  /** A passkey was registered once, so this isn't the first visit. */
  readonly owner: boolean;
  /** There is a passkey to sign in with (none right after a recovery). */
  readonly passkey: boolean;
  readonly signedIn: boolean;
}

export type AuthStatus = { readonly kind: "loading" } | { readonly kind: "unreachable" } | ({ readonly kind: "known" } & AuthState);

/** The login state, refreshed on demand and whenever the API answers 401. */
export function useAuth(): [AuthStatus, () => Promise<void>] {
  const [status, setStatus] = useState<AuthStatus>({ kind: "loading" });
  const refresh = useCallback(async () => {
    try {
      const state = await api<AuthState>("/api/auth/state");
      setStatus({ kind: "known", ...state });
    } catch {
      setStatus({ kind: "unreachable" });
    }
  }, []);
  useEffect(() => {
    void refresh();
    const onSignedOut = () => void refresh();
    window.addEventListener(SIGNED_OUT, onSignedOut);
    return () => window.removeEventListener(SIGNED_OUT, onSignedOut);
  }, [refresh]);
  return [status, refresh];
}
