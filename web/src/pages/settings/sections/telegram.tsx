import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import type { SettingsSection } from "../sections";
import { pairingHint, telegramStatus, type TelegramPairing, type TelegramView } from "../telegram";

/**
 * Settings → Telegram (qbot#21): connect a bot made with @BotFather (its token goes to the
 * Keychain, checked with Telegram first), pair it with the Owner by a one-time code sent to it as
 * `/pair <code>`, or disconnect it. Only the paired Owner is ever answered.
 */
export function Telegram() {
  const [view, setView] = useState<TelegramView>();
  const [loadError, setLoadError] = useState<string>();
  const [error, setError] = useState<string>();
  const [token, setToken] = useState("");
  const [pairing, setPairing] = useState<TelegramPairing>();
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setView(await api<TelegramView>("/api/telegram"));
      setLoadError(undefined);
    } catch (caught) {
      setLoadError(problem(caught));
    }
  }, []);
  useEffect(() => void load(), [load]);

  async function run(work: () => Promise<void>) {
    setBusy(true);
    try {
      await work();
      setError(undefined);
    } catch (caught) {
      setError(problem(caught));
    } finally {
      setBusy(false);
    }
  }

  async function connect(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    await run(async () => {
      setView(await api<TelegramView>("/api/telegram", { method: "PUT", body: { token } }));
      setToken("");
      showToast({ kind: "success", title: "Telegram connected" });
    });
  }

  async function disconnect() {
    await run(async () => {
      setView(await api<TelegramView>("/api/telegram", { method: "DELETE" }));
      setPairing(undefined);
      showToast({ kind: "success", title: "Telegram disconnected" });
    });
  }

  async function pair() {
    await run(async () => {
      setPairing(await api<TelegramPairing>("/api/telegram/pairing", { method: "POST", body: {} }));
    });
  }

  // While a pairing code waits, look again now and then, so "paired" shows once it is used.
  useEffect(() => {
    if (pairing === undefined || view?.paired) return;
    const timer = setInterval(() => void load(), 3000);
    return () => clearInterval(timer);
  }, [pairing, view?.paired, load]);

  if (loadError !== undefined) return <p className="m-0 text-sm text-failed">Couldn&apos;t read Telegram&apos;s settings: {loadError}</p>;
  if (view === undefined) return <p className="m-0 text-sm text-muted-foreground">Reading Telegram&apos;s settings…</p>;
  const connected = view.state !== "not-connected";
  return (
    <div className="flex flex-col gap-4">
      <p className="m-0 text-sm text-muted-foreground">
        Talk to qbot from your phone: a message to the bot is a question, and its answer, Proposals to approve and your schedules&apos; runs come back there.{" "}
        {view.privacy}
      </p>
      <p className="m-0 text-sm" data-testid="telegram-status">
        {telegramStatus(view)}
      </p>
      {!connected && (
        <form onSubmit={(event) => void connect(event)} className="flex flex-col gap-2" aria-label="Connect Telegram">
          <Label htmlFor="telegram-token">Bot token</Label>
          <p className="m-0 text-xs text-muted-foreground">
            In Telegram, open @BotFather, send /newbot, and paste the token it gives you. qbot checks it with Telegram and keeps it in this Mac&apos;s Keychain.
          </p>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              id="telegram-token"
              type="password"
              autoComplete="off"
              value={token}
              maxLength={200}
              onChange={(event) => setToken(event.target.value)}
              className="min-w-0 flex-1"
            />
            <Button type="submit" disabled={busy || token.trim() === ""}>
              Connect
            </Button>
          </div>
        </form>
      )}
      {connected && (
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" onClick={() => void pair()} disabled={busy || view.state !== "connected"}>
            {view.paired ? "Pair again" : "Make a pairing code"}
          </Button>
          <Button type="button" variant="ghost" className="text-failed" onClick={() => void disconnect()} disabled={busy}>
            Disconnect
          </Button>
        </div>
      )}
      {pairing !== undefined && connected && (
        <div className="flex flex-col gap-1 rounded-md border p-3" data-testid="telegram-pairing">
          <code className="font-mono text-lg">{pairing.code}</code>
          <p className="m-0 text-sm text-muted-foreground">{pairingHint(pairing, view.bot)}</p>
        </div>
      )}
      {error !== undefined && <p className="m-0 text-sm text-failed">{error}</p>}
    </div>
  );
}

export const section: SettingsSection = { id: "telegram", title: "Telegram", order: 40, Component: Telegram };
