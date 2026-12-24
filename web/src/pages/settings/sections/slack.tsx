import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import type { SettingsSection } from "../sections";
import { claimHint, slackStatus, type SlackClaim, type SlackView } from "../slack";

/**
 * Settings → Slack (qbot#20): make qbot's own Slack app from a manifest, paste its two tokens
 * (checked with Slack, then kept in the Keychain, never shown again), and claim it with a one-time
 * code DMed to the bot. It answers only the Owner who claimed it.
 */
export function Slack() {
  const [view, setView] = useState<SlackView>();
  const [loadError, setLoadError] = useState<string>();
  const [error, setError] = useState<string>();
  const [botToken, setBotToken] = useState("");
  const [appToken, setAppToken] = useState("");
  const [claim, setClaim] = useState<SlackClaim>();
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setView(await api<SlackView>("/api/slack"));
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
      setView(await api<SlackView>("/api/slack/tokens", { method: "PUT", body: { botToken, appToken } }));
      setBotToken("");
      setAppToken("");
      showToast({ kind: "success", title: "Slack connected" });
    });
  }

  async function disconnect() {
    await run(async () => {
      setView(await api<SlackView>("/api/slack/tokens", { method: "DELETE" }));
      setClaim(undefined);
      showToast({ kind: "success", title: "Slack disconnected" });
    });
  }

  async function startClaim() {
    await run(async () => {
      setClaim(await api<SlackClaim>("/api/slack/claim", { method: "POST", body: {} }));
      await load();
    });
  }

  async function forgetOwner() {
    await run(async () => {
      setView(await api<SlackView>("/api/slack/owner", { method: "DELETE" }));
      setClaim(undefined);
    });
  }

  async function copyManifest(manifest: string) {
    try {
      await navigator.clipboard.writeText(manifest);
      showToast({ kind: "success", title: "Manifest copied" });
    } catch {
      setError("Couldn't copy it: select the manifest and copy it yourself.");
    }
  }

  // While connecting, or while a claim code waits, look again now and then.
  const waiting = view?.state === "connecting" || (claim !== undefined && view?.owner === null);
  useEffect(() => {
    if (!waiting) return;
    const timer = setInterval(() => void load(), 3000);
    return () => clearInterval(timer);
  }, [waiting, load]);

  if (loadError !== undefined) return <p className="m-0 text-sm text-failed">Couldn&apos;t read Slack&apos;s settings: {loadError}</p>;
  if (view === undefined) return <p className="m-0 text-sm text-muted-foreground">Reading Slack&apos;s settings…</p>;
  const connected = view.state !== "off";
  return (
    <div className="flex flex-col gap-4">
      <p className="m-0 text-sm text-muted-foreground">
        Ask qbot from Slack: DM its app, or mention it in a channel. Answers, Proposals to approve and your schedules&apos; runs come back there. It
        connects out to Slack (Socket Mode), so nothing on this Mac is open to the internet.
      </p>
      <p className="m-0 text-sm" data-testid="slack-status">
        {slackStatus(view)}
      </p>
      {!connected && (
        <>
          <ol className="m-0 flex list-decimal flex-col gap-2 pl-5 text-sm">
            <li>
              <a href={view.newAppUrl} target="_blank" rel="noreferrer" className="underline">
                Create qbot&apos;s Slack app
              </a>{" "}
              from this manifest (choose &ldquo;From a manifest&rdquo;, pick your workspace, and paste it if it isn&apos;t filled in), then install it to
              the workspace.
              <div className="mt-2 flex flex-col gap-1">
                <textarea
                  readOnly
                  aria-label="Slack app manifest"
                  value={view.manifest}
                  rows={6}
                  className="w-full rounded-md border bg-muted p-2 font-mono text-xs"
                />
                <div>
                  <Button type="button" variant="ghost" onClick={() => void copyManifest(view.manifest)}>
                    Copy the manifest
                  </Button>
                </div>
              </div>
            </li>
            <li>
              Copy the <em>Bot User OAuth Token</em> (OAuth &amp; Permissions, starts with xoxb-) and make an <em>App-Level Token</em> with the
              connections:write scope (Basic Information, starts with xapp-). Paste both below.
            </li>
          </ol>
          <form onSubmit={(event) => void connect(event)} className="flex flex-col gap-2" aria-label="Connect Slack">
            <Label htmlFor="slack-bot-token">Bot token</Label>
            <Input
              id="slack-bot-token"
              type="password"
              autoComplete="off"
              value={botToken}
              maxLength={300}
              onChange={(event) => setBotToken(event.target.value)}
            />
            <Label htmlFor="slack-app-token">App token</Label>
            <Input
              id="slack-app-token"
              type="password"
              autoComplete="off"
              value={appToken}
              maxLength={300}
              onChange={(event) => setAppToken(event.target.value)}
            />
            <p className="m-0 text-xs text-muted-foreground">qbot checks both with Slack and keeps them in this Mac&apos;s Keychain.</p>
            <div>
              <Button type="submit" disabled={busy || botToken.trim() === "" || appToken.trim() === ""}>
                Connect
              </Button>
            </div>
          </form>
        </>
      )}
      {connected && (
        <div className="flex flex-wrap items-center gap-2">
          <Button type="button" onClick={() => void startClaim()} disabled={busy}>
            {view.owner === null ? "Make a claim code" : "Claim again"}
          </Button>
          {view.owner !== null && (
            <Button type="button" variant="ghost" onClick={() => void forgetOwner()} disabled={busy}>
              Forget the owner
            </Button>
          )}
          <Button type="button" variant="ghost" className="text-failed" onClick={() => void disconnect()} disabled={busy}>
            Disconnect
          </Button>
        </div>
      )}
      {claim !== undefined && connected && view.claimExpiresAt !== null && (
        <div className="flex flex-col gap-1 rounded-md border p-3" data-testid="slack-claim">
          <code className="font-mono text-lg">{claim.code}</code>
          <p className="m-0 text-sm text-muted-foreground">{claimHint(claim, view.bot)}</p>
        </div>
      )}
      {view.claimRefusal !== null && <p className="m-0 text-sm text-failed">{view.claimRefusal}</p>}
      {view.chartsProblem != null && (
        <p data-testid="slack-charts-problem" className="m-0 text-sm text-needs-you">
          {view.chartsProblem}
        </p>
      )}
      {view.filesProblem != null && (
        <p data-testid="slack-files-problem" className="m-0 text-sm text-needs-you">
          {view.filesProblem}
        </p>
      )}
      {error !== undefined && <p className="m-0 text-sm text-failed">{error}</p>}
    </div>
  );
}

export const section: SettingsSection = { id: "slack", title: "Slack", order: 35, Component: Slack };
