import { CircleAlert, Copy, KeyRound } from "lucide-react";
import { useState, type FormEvent, type ReactNode } from "react";
import { QbotName } from "@/components/shell/logo";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { createPasskey, getPasskey, passkeyProblem, type CreationOptionsJSON, type RequestOptionsJSON } from "@/lib/webauthn";

/**
 * The login screens, a centred card outside the app shell (software-factory's login look):
 * register a passkey on first visit (or after a recovery), save the recovery code, sign in with
 * the passkey, or use the recovery code.
 */
function LoginCard({ title, intro, error, children }: { title: string; intro: ReactNode; error?: string; children: ReactNode }) {
  return (
    <main className="flex min-h-dvh items-center justify-center px-4 py-10">
      <div className="flex w-full max-w-[400px] flex-col gap-6">
        <div className="flex justify-center">
          <QbotName />
        </div>
        <section aria-labelledby="login-heading" className="flex flex-col gap-5 rounded-xl border border-border-subtle bg-card p-6">
          <div className="flex flex-col gap-1.5">
            <h1 id="login-heading" className="m-0 text-xl font-semibold">
              {title}
            </h1>
            <p className="m-0 text-sm text-muted-foreground">{intro}</p>
          </div>
          {error !== undefined && (
            <p role="alert" id="login-error" className="m-0 flex items-center gap-2 rounded-lg border border-failed/40 bg-failed/10 px-3 py-2 text-sm text-failed">
              <CircleAlert aria-hidden className="size-4 shrink-0" />
              {error}
            </p>
          )}
          {children}
        </section>
      </div>
    </main>
  );
}

function failure(error: unknown): string {
  return passkeyProblem(error) ?? problem(error);
}

/** First visit, or right after a recovery: make a passkey on this Mac. */
export function RegisterScreen({ afterRecovery, onRegistered }: { afterRecovery: boolean; onRegistered: (recoveryCode: string | null) => void }) {
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  async function register() {
    setBusy(true);
    setError(undefined);
    try {
      const options = await api<CreationOptionsJSON>("/api/auth/register/options", { method: "POST" });
      const credential = await createPasskey(options);
      const { recoveryCode } = await api<{ recoveryCode: string | null }>("/api/auth/register", { body: credential });
      onRegistered(recoveryCode);
    } catch (caught) {
      setError(failure(caught));
    } finally {
      setBusy(false);
    }
  }
  return (
    <LoginCard
      title={afterRecovery ? "Register a new passkey" : "Welcome to qbot"}
      intro={
        afterRecovery
          ? "Your recovery code removed your old passkeys. Register a passkey to sign in next time."
          : "Register a passkey to sign in: Touch ID on this Mac, or a passkey on your phone. qbot has no password."
      }
      error={error}
    >
      <Button className="w-full" onClick={() => void register()} disabled={busy} autoFocus>
        <KeyRound aria-hidden />
        Register a passkey
      </Button>
    </LoginCard>
  );
}

/** The recovery code, shown once. */
export function RecoveryCodeScreen({ code, renewed, onDone }: { code: string; renewed: boolean; onDone: () => void }) {
  async function copy() {
    try {
      await navigator.clipboard.writeText(code);
      showToast({ kind: "success", title: "Recovery code copied" });
    } catch {
      showToast({ kind: "error", title: "Couldn't copy it: select the code and copy it by hand" });
    }
  }
  return (
    <LoginCard
      title={renewed ? "Save your new recovery code" : "Save your recovery code"}
      intro={
        renewed
          ? "Your old code is used up. If you lose your passkey, this new code signs you in once. qbot won't show it again."
          : "If you lose your passkey, this code signs you in once. qbot won't show it again."
      }
    >
      <p aria-label="Recovery code" className="m-0 rounded-lg border border-border bg-background px-3 py-3 text-center font-mono text-base tracking-wider select-all">
        {code}
      </p>
      <div className="flex gap-2.5">
        <Button variant="outline" className="flex-1" onClick={() => void copy()}>
          <Copy aria-hidden />
          Copy
        </Button>
        <Button className="flex-1" onClick={onDone}>
          I&apos;ve saved it
        </Button>
      </div>
    </LoginCard>
  );
}

/** Signed out: the passkey, or the recovery code. */
export function SignInScreen({ onSignedIn, onRecovered }: { onSignedIn: () => void; onRecovered: (recoveryCode: string) => void }) {
  const [mode, setMode] = useState<"passkey" | "recovery">("passkey");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  const [code, setCode] = useState("");

  async function signIn() {
    setBusy(true);
    setError(undefined);
    try {
      const options = await api<RequestOptionsJSON>("/api/auth/sign-in/options", { method: "POST" });
      const credential = await getPasskey(options);
      await api<undefined>("/api/auth/sign-in", { body: credential });
      showToast({ kind: "success", title: "Signed in" });
      onSignedIn();
    } catch (caught) {
      setError(failure(caught));
    } finally {
      setBusy(false);
    }
  }

  async function recover(event: FormEvent) {
    event.preventDefault();
    setBusy(true);
    setError(undefined);
    try {
      const { recoveryCode } = await api<{ recoveryCode: string }>("/api/auth/recover", { body: { code } });
      onRecovered(recoveryCode);
    } catch (caught) {
      setError(failure(caught));
    } finally {
      setBusy(false);
    }
  }

  function switchTo(next: "passkey" | "recovery") {
    setMode(next);
    setError(undefined);
  }

  if (mode === "recovery") {
    return (
      <LoginCard title="Use your recovery code" intro="It signs you in once and removes your passkeys, so you can register a new one." error={error}>
        <form className="flex flex-col gap-4" onSubmit={(event) => void recover(event)}>
          <Label>
            Recovery code
            <Input
              name="recovery-code"
              autoComplete="off"
              spellCheck={false}
              required
              autoFocus
              className="font-mono"
              value={code}
              onChange={(event) => setCode(event.target.value)}
              aria-invalid={error !== undefined || undefined}
              aria-describedby={error !== undefined ? "login-error" : undefined}
            />
          </Label>
          <Button type="submit" className="w-full" disabled={busy}>
            Sign in
          </Button>
        </form>
        <Button variant="link" className="text-link" onClick={() => switchTo("passkey")}>
          Sign in with a passkey instead
        </Button>
      </LoginCard>
    );
  }
  return (
    <LoginCard title="Sign in" intro="Sign in to qbot with your passkey." error={error}>
      <Button className="w-full" onClick={() => void signIn()} disabled={busy} autoFocus>
        <KeyRound aria-hidden />
        Sign in with a passkey
      </Button>
      <Button variant="link" className="text-link" onClick={() => switchTo("recovery")}>
        Use your recovery code
      </Button>
    </LoginCard>
  );
}
