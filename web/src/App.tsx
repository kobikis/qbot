import { useState } from "react";
import { RecoveryCodeScreen, RegisterScreen, SignInScreen } from "@/auth/login";
import { useAuth } from "@/auth/use-auth";
import { AppShell } from "@/components/shell/app-shell";
import { Toaster } from "@/components/ui/sonner";

/**
 * The UI's root: the login screens until the Owner is signed in with a passkey, then the app
 * shell. A recovery code is shown once, right after the registration or recovery that made it.
 */
export function App() {
  const [auth, refresh] = useAuth();
  const [code, setCode] = useState<{ value: string; renewed: boolean }>();

  function screen() {
    if (code !== undefined) {
      return (
        <RecoveryCodeScreen
          code={code.value}
          renewed={code.renewed}
          onDone={() => {
            setCode(undefined);
            void refresh();
          }}
        />
      );
    }
    if (auth.kind === "loading") return null;
    if (auth.kind === "unreachable") {
      return (
        <main className="flex min-h-dvh items-center justify-center px-4">
          <p role="alert" className="m-0 text-sm text-failed">
            qbot didn&apos;t answer. Is it running?
          </p>
        </main>
      );
    }
    if (!auth.signedIn && !auth.owner) return <RegisterScreen afterRecovery={false} onRegistered={(value) => afterRegistering(value)} />;
    if (!auth.signedIn) return <SignInScreen onSignedIn={() => void refresh()} onRecovered={(value) => setCode({ value, renewed: true })} />;
    if (!auth.passkey) return <RegisterScreen afterRecovery onRegistered={(value) => afterRegistering(value)} />;
    return <AppShell onSignedOut={() => void refresh()} />;
  }

  function afterRegistering(recoveryCode: string | null) {
    if (recoveryCode !== null) setCode({ value: recoveryCode, renewed: false });
    else void refresh();
  }

  return (
    <>
      {screen()}
      <Toaster position="bottom-right" />
    </>
  );
}
