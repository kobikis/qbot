import { Plug } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState, type FormEvent } from "react";
import { Route, Routes, useLocation, useNavigate } from "react-router";
import { Button } from "@/components/ui/button";
import { CollapseAll, CollapseToggle } from "@/components/ui/collapsible";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { api, problem } from "@/lib/api";
import { useOpenCards, type OpenCards } from "@/lib/open-cards";
import { showToast } from "@/lib/toast";
import { cn } from "@/lib/utils";
import {
  REVIEW_LABELS,
  SIGN_IN_LABELS,
  STATUS_LABELS,
  SWITCH_CHOICES,
  accessLine,
  connectionNameProblem,
  connectionNeeds,
  readsToAllow,
  schemaText,
  secretToPaste,
  signInReturn,
  startingAccess,
  toolCountLine,
  toolsNeeds,
  waitingSummary,
  type Access,
  type McpConnection,
  type McpPage,
  type McpTool,
  type SignIn,
  type SignInChoice,
  type SignInFinished,
  type Switch,
} from "../connections";
import type { SettingsSection } from "../sections";

const SELECT_CLASSES =
  "h-[34px] w-full rounded-lg border border-border bg-background px-2.5 text-sm text-foreground outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50";

/** Where an MCP connection's API lives. */
function path(name: string, rest = ""): string {
  return `/api/mcp/${encodeURIComponent(name)}${rest}`;
}

/**
 * Settings → Connections (qbot#16): MCP servers qbot may call, each tool Off, Ask or On. qbot
 * calls them itself, behind the gateway; their tokens stay in the Keychain. `signed-in` is where an
 * authorization server sends the Owner's browser back after Connect.
 */
export function Connections() {
  return (
    <Routes>
      <Route index element={<ConnectionList />} />
      <Route path="signed-in" element={<SignedIn />} />
    </Routes>
  );
}

/** Hands the code the authorization server sent back to qbot (once), then shows the list. */
function SignedIn() {
  const location = useLocation();
  const navigate = useNavigate();
  const sent = useRef(false);
  useEffect(() => {
    if (sent.current) return;
    sent.current = true;
    const fields = signInReturn(location.search);
    const finish = async () => {
      if (fields === undefined) {
        showToast({ kind: "error", title: "That sign-in didn't come back to qbot", description: "Press Connect to try again." });
      } else {
        try {
          const finished = await api<SignInFinished>("/api/mcp/sign-in/finish", { body: fields });
          showToast({ kind: finished.outcome === "connected" ? "success" : "error", title: finished.words });
        } catch (caught) {
          showToast({ kind: "error", title: "Couldn't finish signing in", description: problem(caught) });
        }
      }
      void navigate("/settings/connections", { replace: true });
    };
    void finish();
  }, [location.search, navigate]);
  return (
    <p role="status" className="m-0 text-sm text-muted-foreground">
      Finishing the sign-in…
    </p>
  );
}

function ConnectionList() {
  const [page, setPage] = useState<McpPage>();
  const [loadError, setLoadError] = useState<string>();
  const load = useCallback(async () => {
    try {
      setPage(await api<McpPage>("/api/mcp"));
      setLoadError(undefined);
    } catch (caught) {
      setLoadError(problem(caught));
    }
  }, []);
  useEffect(() => void load(), [load]);

  // Each card, and each card's tool list, shows open or closed as the Owner left it (qbot#40).
  const cards = useOpenCards("connection");
  const toolLists = useOpenCards("connection-tools");
  function setAll(open: boolean) {
    for (const connection of page?.connections ?? []) {
      cards.setOpen(connection.name, open, connectionNeeds(connection));
      if (open) toolLists.setOpen(connection.name, true, toolsNeeds(connection));
    }
  }

  const replace = useCallback((changed: McpConnection) => {
    setPage((current) => current && { ...current, connections: current.connections.map((c) => (c.name === changed.name ? changed : c)) });
  }, []);

  return (
    <div className="flex min-w-0 flex-col gap-6">
      <p className="m-0 text-sm text-muted-foreground">
        MCP servers qbot may use. Each tool is Off, Ask (qbot proposes each call in the Inbox) or On (qbot calls it without asking). qbot calls the
        server itself and keeps its tokens in this Mac&apos;s Keychain; the agent never sees them.
      </p>
      {loadError !== undefined && (
        <p role="alert" className="m-0 text-sm text-failed">
          Couldn&apos;t list the connections: {loadError}
        </p>
      )}
      {page !== undefined &&
        (page.connections.length === 0 ? (
          <p className="m-0 text-sm text-muted-foreground">No connections yet.</p>
        ) : (
          <div className="flex flex-col gap-2">
            <CollapseAll onCollapseAll={() => setAll(false)} onExpandAll={() => setAll(true)} />
            <ul aria-label="Connections" className="m-0 flex list-none flex-col gap-4 p-0">
              {page.connections.map((connection) => (
                <ConnectionCard
                  key={connection.name}
                  connection={connection}
                  redirectUri={page.redirectUri}
                  cards={cards}
                  toolLists={toolLists}
                  onChanged={replace}
                  onRemoved={load}
                />
              ))}
            </ul>
          </div>
        ))}
      {page !== undefined && <AddConnection page={page} onAdded={load} />}
    </div>
  );
}

/**
 * A connection's secret, pasted on its card: a header-token connection's token, or the Owner's
 * own OAuth client before Connect. A connection imported from software-factory comes without one.
 */
function PasteSecret({ connection, redirectUri, onChanged }: { connection: McpConnection; redirectUri: string; onChanged: (changed: McpConnection) => void }) {
  const wanted = secretToPaste(connection);
  const [token, setToken] = useState("");
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [sending, setSending] = useState(false);
  if (wanted === undefined) return null;

  async function save(event: FormEvent) {
    event.preventDefault();
    setSending(true);
    const body = wanted === "token" ? { token: token.trim() } : { clientId: clientId.trim(), clientSecret: clientSecret.trim() || null };
    const saved = await changeConnection(
      () => api<McpConnection>(path(connection.name, "/secret"), { method: "PUT", body }),
      onChanged,
      wanted === "token" ? "Couldn't save the token" : "Couldn't save the client",
    );
    setSending(false);
    if (!saved) return;
    setToken("");
    setClientId("");
    setClientSecret("");
    showToast({
      kind: "success",
      title: wanted === "token" ? `Saved ${connection.name}'s token` : `Saved ${connection.name}'s client`,
      description: wanted === "token" ? "It's in the Keychain. qbot listed the server's tools." : "It's in the Keychain. Press Connect to sign in.",
    });
  }

  return (
    <form aria-label={wanted === "token" ? `Token for ${connection.name}` : `OAuth client for ${connection.name}`} onSubmit={(event) => void save(event)} className="flex flex-wrap items-end gap-2">
      {wanted === "token" ? (
        <Label className="min-w-0 flex-1">
          Token
          <Input name="paste-token" type="password" autoComplete="off" required value={token} onChange={(event) => setToken(event.target.value)} />
        </Label>
      ) : (
        <>
          <p className="m-0 w-full text-xs text-muted-foreground">
            If this server doesn&apos;t register qbot by itself (Google&apos;s and Slack&apos;s don&apos;t), give your OAuth client the redirect URL{" "}
            <code className="font-mono break-all text-foreground">{redirectUri}</code>, paste its ID and secret here, then press Connect.
          </p>
          <Label className="min-w-0 flex-1">
            Client ID
            <Input name="paste-client-id" autoComplete="off" spellCheck={false} className="font-mono" required value={clientId} onChange={(event) => setClientId(event.target.value)} />
          </Label>
          <Label className="min-w-0 flex-1">
            Client secret (optional)
            <Input name="paste-client-secret" type="password" autoComplete="off" value={clientSecret} onChange={(event) => setClientSecret(event.target.value)} />
          </Label>
        </>
      )}
      <Button type="submit" size="sm" variant="outline" disabled={sending}>
        {wanted === "token" ? "Save token" : "Save client"}
      </Button>
    </form>
  );
}

/** Runs a change that answers with the connection's view; a refusal is a toast. */
async function changeConnection(run: () => Promise<McpConnection>, onChanged: (changed: McpConnection) => void, failed: string): Promise<boolean> {
  try {
    onChanged(await run());
    return true;
  } catch (caught) {
    showToast({ kind: "error", title: failed, description: problem(caught) });
    return false;
  }
}

/**
 * A connection's card. Collapsed, it is one line: its name, status and tools counted by switch. It
 * shows open by default when it needs the Owner (`connectionNeeds`), and its tool list folds on its
 * own.
 */
function ConnectionCard({
  connection,
  redirectUri,
  cards,
  toolLists,
  onChanged,
  onRemoved,
}: {
  connection: McpConnection;
  redirectUri: string;
  cards: OpenCards;
  toolLists: OpenCards;
  onChanged: (changed: McpConnection) => void;
  onRemoved: () => Promise<void>;
}) {
  const [busy, setBusy] = useState(false);
  const [removing, setRemoving] = useState(false);
  // Choosing what the sign-in may do, before the browser goes to the server's consent page.
  const [choosing, setChoosing] = useState<{ choice: SignInChoice; access: Access; tool?: string; asked: number }>();
  const titleId = useId();
  const bodyId = useId();
  const toolsId = useId();
  const waiting = waitingSummary(connection);
  const reads = readsToAllow(connection);
  const needs = connectionNeeds(connection);
  const open = cards.isOpen(connection.name, needs);
  const toolsNeed = toolsNeeds(connection);
  const toolsOpen = toolLists.isOpen(connection.name, toolsNeed, true);

  async function run(work: () => Promise<unknown>) {
    setBusy(true);
    try {
      await work();
    } finally {
      setBusy(false);
    }
  }

  async function signIn(work: () => Promise<void>) {
    try {
      await work();
    } catch (caught) {
      showToast({ kind: "error", title: "Couldn't start signing in", description: problem(caught) });
    }
  }

  async function goSignIn(access: Access) {
    const { url } = await api<{ url: string }>(path(connection.name, "/sign-in"), { body: { access } });
    window.location.assign(url);
  }

  /** Asks what the sign-in may do, where the server offers a choice. `tool`: what needs more. */
  async function connect(access: Access, tool?: string) {
    const choice = await api<SignInChoice>(path(connection.name, "/sign-in"));
    if (choice.readOnly === null) await goSignIn("full");
    else setChoosing({ choice, access, asked: Date.now(), ...(tool !== undefined && { tool }) });
  }

  async function remove() {
    try {
      await api<undefined>(path(connection.name), { method: "DELETE" });
      showToast({ kind: "success", title: `Removed ${connection.name}`, description: "Its tokens are deleted from the Keychain." });
      await onRemoved();
    } catch (caught) {
      showToast({ kind: "error", title: "Couldn't remove the connection", description: problem(caught) });
    }
  }

  return (
    <li aria-labelledby={titleId} className="flex flex-col gap-3 rounded-xl border border-border bg-card px-4 py-3.5">
      <h3 className="m-0 flex text-sm font-normal">
        <CollapseToggle open={open} onOpenChange={(next) => cards.setOpen(connection.name, next, needs)} controls={bodyId} className="flex-1">
          <span className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-0.5">
            <Plug aria-hidden className="size-4 shrink-0 text-muted-foreground" />
            <span id={titleId} className="font-mono font-semibold">
              {connection.name}
            </span>{" "}
            <span
              data-testid="connection-status"
              className={cn("rounded-full border px-2 text-2xs", connection.status === "needs-attention" ? "border-failed/40 text-failed" : connection.status === "connected" ? "border-border text-foreground" : "border-border-subtle text-muted-foreground")}
            >
              {STATUS_LABELS[connection.status]}
            </span>{" "}
            <span data-testid="tool-count" className="text-xs text-muted-foreground">
              {toolCountLine(connection)}
            </span>
          </span>
        </CollapseToggle>
      </h3>
      <div id={bodyId} hidden={!open} className="flex flex-col gap-3">
        <div className="flex flex-wrap items-start justify-between gap-3">
          <div className="flex min-w-0 flex-col gap-0.5">
            <span className="truncate font-mono text-xs text-muted-foreground">{connection.url}</span>
            <span className="text-xs text-muted-foreground">
              Sign-in: {SIGN_IN_LABELS[connection.signIn]}
              {connection.header !== null && ` (${connection.header})`} · Run by {connection.operator}
            </span>
          </div>
          <div className="flex flex-wrap gap-2">
            {connection.signIn === "oauth" && (
              <Button size="sm" variant={connection.signedIn ? "outline" : "default"} disabled={busy} onClick={() => void run(() => signIn(() => connect(startingAccess(connection))))}>
                {connection.signedIn ? "Sign in again" : "Connect"}
              </Button>
            )}
            {connection.signedIn && (
              <Button
                size="sm"
                variant="outline"
                disabled={busy}
                onClick={() => void run(() => changeConnection(() => api<McpConnection>(path(connection.name, "/check"), { method: "POST" }), onChanged, "Couldn't check the connection"))}
              >
                Check
              </Button>
            )}
            {!removing ? (
              <Button size="sm" variant="ghost" onClick={() => setRemoving(true)}>
                Remove
              </Button>
            ) : (
              <span className="flex items-center gap-2">
                <span className="text-sm">Remove {connection.name} and delete its tokens?</span>
                <Button size="sm" variant="destructive" onClick={() => void remove()}>
                  Remove
                </Button>
                <Button size="sm" variant="ghost" onClick={() => setRemoving(false)}>
                  Cancel
                </Button>
              </span>
            )}
          </div>
        </div>
        {choosing !== undefined && (
          <ChooseAccess
            key={choosing.asked}
            connection={connection.name}
            tool={choosing.tool}
            choice={choosing.choice}
            access={choosing.access}
            busy={busy}
            onChoose={(access) => setChoosing({ ...choosing, access })}
            onContinue={() => void run(() => signIn(() => goSignIn(choosing.access)))}
            onCancel={() => setChoosing(undefined)}
          />
        )}
        <Granted connection={connection} />
        {connection.problem !== null && (
          <p role="alert" className="m-0 text-sm text-failed">
            {connection.problem}
          </p>
        )}
        {connection.signInProblem !== null && connection.signInProblem !== connection.problem && (
          <p role="alert" className="m-0 text-sm text-failed">
            {connection.signInProblem}
          </p>
        )}
        {connection.signIn === "oauth" && !connection.signedIn && connection.signInProblem === null && connection.problem === null && (
          <p className="m-0 text-sm text-muted-foreground">Press Connect to sign in. qbot lists the server&apos;s tools once you have.</p>
        )}
        <PasteSecret connection={connection} redirectUri={redirectUri} onChanged={onChanged} />
        {waiting !== undefined && <p className="m-0 text-sm text-needs-you">{waiting} qbot doesn&apos;t use them until you do.</p>}
        <MayReceiveReads connection={connection} onChanged={onChanged} />
        <PublicAnswers connection={connection} onChanged={onChanged} />
        {connection.tools.length > 0 && (
          <>
            <div className="flex flex-wrap items-center justify-between gap-2">
              <h4 className="m-0 flex text-xs font-medium text-muted-foreground">
                <CollapseToggle open={toolsOpen} onOpenChange={(next) => toolLists.setOpen(connection.name, next, toolsNeed)} controls={toolsId} className="[&>svg]:mt-0 [&>svg]:size-3.5">
                  Tools
                </CollapseToggle>
              </h4>
              <Button
                size="xs"
                variant="outline"
                disabled={busy || reads.length === 0}
                onClick={() => void run(() => changeConnection(() => api<McpConnection>(path(connection.name, "/allow-reads"), { method: "POST" }), onChanged, "Couldn't allow the reads"))}
              >
                Allow all reads
              </Button>
            </div>
            <ul
              id={toolsId}
              hidden={!toolsOpen}
              aria-label={`Tools of ${connection.name}`}
              className="m-0 flex list-none flex-col divide-y divide-border-subtle rounded-lg border border-border-subtle p-0"
            >
              {connection.tools.map((tool) => (
                <ToolRow
                  key={tool.name}
                  connection={connection.name}
                  tool={tool}
                  onChanged={onChanged}
                  onNeedsMore={() => void run(() => signIn(() => connect("full", tool.name)))}
                />
              ))}
            </ul>
          </>
        )}
      </div>
    </li>
  );
}

/** Scopes, as the server names them: plain text. */
function ScopeList({ scopes, label }: { scopes: readonly string[]; label: string }) {
  return (
    <ul aria-label={label} className="m-0 mt-1 flex list-none flex-col gap-0.5 p-0 font-mono text-xs break-all text-muted-foreground">
      {scopes.map((scope) => (
        <li key={scope}>{scope}</li>
      ))}
    </ul>
  );
}

/** What the last sign-in was granted, as the server said. */
function Granted({ connection }: { connection: McpConnection }) {
  const line = accessLine(connection);
  if (line === undefined) return null;
  const scopes = connection.grantedScopes ?? [];
  return (
    <div className="flex flex-col gap-1">
      {scopes.length === 0 ? (
        <p className="m-0 text-xs text-muted-foreground">{line}</p>
      ) : (
        <details>
          <summary className="cursor-pointer text-xs text-muted-foreground">
            {line} · {scopes.length === 1 ? "1 scope granted" : `${scopes.length} scopes granted`}
          </summary>
          <ScopeList scopes={scopes} label={`Scopes granted to ${connection.name}`} />
        </details>
      )}
      {connection.grantedMore && (
        <p className="m-0 text-sm text-needs-you">
          You chose read-only, but the server granted more than that. qbot keeps the tools that change things Off all the same. Some servers add to
          what you granted before: to cut it down, remove qbot&apos;s access on the server&apos;s own site, then sign in again.
        </p>
      )}
    </div>
  );
}

/** What the sign-in may do: read-only or everything the server offers, with the exact scopes. */
function ChooseAccess({
  connection,
  tool,
  choice,
  access,
  busy,
  onChoose,
  onContinue,
  onCancel,
}: {
  connection: string;
  tool: string | undefined;
  choice: SignInChoice;
  access: Access;
  busy: boolean;
  onChoose: (access: Access) => void;
  onContinue: () => void;
  onCancel: () => void;
}) {
  const id = useId();
  const panel = useRef<HTMLDivElement>(null);
  // Asked from a tool far down the list, the choice would open out of sight.
  useEffect(() => panel.current?.focus(), []);
  const scopes = access === "read-only" ? (choice.readOnly ?? []) : choice.full;
  return (
    <div ref={panel} tabIndex={-1} role="group" aria-labelledby={id} className="flex flex-col gap-2 rounded-lg border border-border bg-background px-3 py-2.5 outline-none">
      <span id={id} className="text-sm font-medium">
        What may qbot do on {connection}?
      </span>
      {tool !== undefined && <p className="m-0 text-sm">{tool} needs more than read-only access. Sign in again with full access, then set it. If it only reads, choose &quot;Treat it as a read&quot; on it instead.</p>}
      <SegmentedControl
        labelledBy={id}
        value={access}
        onChange={onChoose}
        choices={[
          { value: "read-only", label: "Read only", hint: "Tools that change things stay Off." },
          { value: "full", label: "Full access", hint: "Everything the server offers." },
        ]}
      />
      <details>
        <summary className="cursor-pointer text-xs text-muted-foreground">
          {scopes.length === 1 ? "The 1 scope" : `The ${scopes.length} scopes`} qbot asks for
        </summary>
        <ScopeList scopes={scopes} label="Scopes qbot asks for" />
      </details>
      <div className="flex gap-2">
        <Button size="sm" disabled={busy} onClick={onContinue}>
          Continue to sign in
        </Button>
        <Button size="sm" variant="ghost" onClick={onCancel}>
          Cancel
        </Button>
      </div>
    </div>
  );
}

function MayReceiveReads({ connection, onChanged }: { connection: McpConnection; onChanged: (changed: McpConnection) => void }) {
  const on = connection.mayReceiveReads;
  return (
    <ConnectionSwitch
      onChanged={onChanged}
      on={on}
      label="May receive what qbot read"
      description={
        on
          ? "Its On tools stay open after qbot reads your Notes, mail or another server's answers, so what qbot read may reach it."
          : `After qbot reads your data elsewhere in a Task, its On tools close for the rest of that Task (reads from ${connection.operator} itself don't).`
      }
      send={() => api<McpConnection>(path(connection.name, "/may-receive-reads"), { method: "PUT", body: { allowed: !on } })}
    />
  );
}

function PublicAnswers({ connection, onChanged }: { connection: McpConnection; onChanged: (changed: McpConnection) => void }) {
  const on = connection.publicAnswers;
  return (
    <ConnectionSwitch
      onChanged={onChanged}
      on={on}
      label="Its answers are public data"
      description={
        on
          ? "Calling it doesn't count as reading your data, so it never closes your web search or the Browser. Only for a server of public data (prices, news, web pages), never your mail or files."
          : "Its answers count as reading your data: after a call, other servers' On tools and the Browser close for the rest of the chat."
      }
      send={() => api<McpConnection>(path(connection.name, "/public-answers"), { method: "PUT", body: { public: !on } })}
    />
  );
}

function ConnectionSwitch({
  onChanged,
  on,
  label,
  description,
  send,
}: {
  onChanged: (changed: McpConnection) => void;
  on: boolean;
  label: string;
  description: string;
  send: () => Promise<McpConnection>;
}) {
  const id = useId();
  const [sending, setSending] = useState(false);
  return (
    <div className="flex items-center justify-between gap-4 rounded-lg border border-border-subtle px-3 py-2">
      <div className="flex flex-col gap-0.5">
        <span id={`${id}-label`} className="text-sm font-medium">
          {label}
        </span>
        <span id={`${id}-description`} className="text-xs text-muted-foreground">
          {description}
        </span>
      </div>
      <button
        type="button"
        role="switch"
        aria-checked={on}
        aria-labelledby={`${id}-label`}
        aria-describedby={`${id}-description`}
        disabled={sending}
        onClick={async () => {
          setSending(true);
          await changeConnection(send, onChanged, "Couldn't change it");
          setSending(false);
        }}
        className={cn(
          "relative inline-flex h-5 w-9 flex-none items-center rounded-full border border-border transition-colors outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-50",
          on ? "bg-primary" : "bg-muted",
        )}
      >
        <span aria-hidden className={cn("block size-4 rounded-full bg-background shadow-sm transition-transform", on ? "translate-x-4" : "translate-x-0.5")} />
      </button>
    </div>
  );
}

function ToolRow({
  connection,
  tool,
  onChanged,
  onNeedsMore,
}: {
  connection: string;
  tool: McpTool;
  onChanged: (changed: McpConnection) => void;
  onNeedsMore: () => void;
}) {
  const [warning, setWarning] = useState<string>();
  const [busy, setBusy] = useState(false);
  const titleId = useId();
  const toolPath = path(connection, `/tools/${encodeURIComponent(tool.name)}`);

  async function send(work: () => Promise<McpConnection>, failed: string) {
    setBusy(true);
    await changeConnection(work, onChanged, failed);
    setBusy(false);
  }

  function choose(value: Switch, confirmed = false) {
    if (value !== "off" && tool.needsMore) {
      onNeedsMore();
      return;
    }
    if (value === "on" && tool.onWarning !== null && !confirmed) {
      setWarning(tool.onWarning);
      return;
    }
    setWarning(undefined);
    void send(() => api<McpConnection>(`${toolPath}/switch`, { method: "PUT", body: { switch: value, seen: tool.version, confirmed } }), "Couldn't set the tool");
  }

  const relabel = tool.relabelled ? null : tool.kind === "read" ? "action" : "read";
  return (
    <li aria-labelledby={titleId} className="flex flex-col gap-2 px-3 py-2.5">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex min-w-0 flex-wrap items-center gap-2">
          <span id={titleId} className="font-mono text-sm">
            {tool.name}
          </span>
          <span className={cn("rounded-full border px-2 text-2xs", tool.kind === "action" ? "border-needs-you/50 text-needs-you" : "border-border text-muted-foreground")}>
            {tool.kind === "read" ? "Read" : "Action"}
            {tool.relabelled && " (relabelled by you)"}
          </span>
          {tool.review !== null && <span className="rounded-full border border-failed/40 px-2 text-2xs text-failed">{REVIEW_LABELS[tool.review]}</span>}
        </div>
        {tool.review === "gone" ? (
          <Button size="xs" variant="outline" disabled={busy} onClick={() => choose("off")}>
            Forget
          </Button>
        ) : (
          <fieldset disabled={busy || tool.unusable !== null} className="m-0 border-0 p-0">
            <SegmentedControl choices={SWITCH_CHOICES} value={tool.switch} onChange={(value) => choose(value)} label={`${tool.name}: Off, Ask or On`} />
          </fieldset>
        )}
      </div>
      {tool.description !== "" && <p className="m-0 text-sm break-words whitespace-pre-wrap text-muted-foreground">{tool.description}</p>}
      {tool.review === "gone" && <p className="m-0 text-xs text-muted-foreground">The server no longer lists it. Forget it, or Check again later.</p>}
      {tool.needsMore && tool.review !== "gone" && <p className="m-0 text-xs text-muted-foreground">Off while the sign-in is read-only. Turning it on asks you to sign in again; if it only reads, treat it as a read.</p>}
      {tool.unusable !== null && <p className="m-0 text-xs text-failed">{tool.unusable}</p>}
      {warning !== undefined && (
        <div role="alertdialog" aria-label={`Switch ${tool.name} On?`} className="flex flex-col gap-2 rounded-lg border border-failed/40 px-3 py-2.5">
          <p className="m-0 text-sm">{warning}</p>
          <div className="flex gap-2">
            <Button size="sm" variant="destructive" onClick={() => choose("on", true)}>
              Switch On
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setWarning(undefined)}>
              Keep at Ask
            </Button>
          </div>
        </div>
      )}
      {(tool.review === "new" || tool.review === "changed") && (
        <div className="flex flex-col gap-2 rounded-lg bg-muted px-3 py-2.5">
          <p className="m-0 text-sm">
            {tool.review === "new"
              ? "The server added this tool since you last reviewed the list. qbot doesn't use it until you review it."
              : "The server changed this tool since you reviewed it. qbot doesn't use it until you review it again."}
          </p>
          {tool.was !== null && (
            <details>
              <summary className="cursor-pointer text-xs text-muted-foreground">What you reviewed before</summary>
              <p className="m-0 mt-1 text-sm break-words whitespace-pre-wrap">{tool.was.description}</p>
              <pre className="m-0 mt-1 overflow-x-auto font-mono text-xs whitespace-pre-wrap">{schemaText(tool.was.inputSchema)}</pre>
            </details>
          )}
          <Button
            size="xs"
            className="self-start"
            disabled={busy}
            onClick={() => void send(() => api<McpConnection>(`${toolPath}/review`, { body: { seen: tool.version } }), "Couldn't mark it reviewed")}
          >
            Mark reviewed
          </Button>
        </div>
      )}
      <details>
        <summary className="cursor-pointer text-xs text-muted-foreground">Input schema · called {tool.modelName}</summary>
        <pre className="m-0 mt-1 overflow-x-auto rounded-md bg-muted px-3 py-2 font-mono text-xs whitespace-pre-wrap">{schemaText(tool.inputSchema)}</pre>
      </details>
      {tool.review !== "gone" && (
        <Button
          size="xs"
          variant="ghost"
          className="self-start"
          disabled={busy}
          onClick={() => void send(() => api<McpConnection>(`${toolPath}/kind`, { method: "PUT", body: { kind: relabel } }), "Couldn't relabel the tool")}
        >
          {relabel === null ? `Label it as the server does (${tool.serverKind === "read" ? "Read" : "Action"})` : relabel === "action" ? "Treat it as an action" : "Treat it as a read"}
        </Button>
      )}
    </li>
  );
}

function AddConnection({ page, onAdded }: { page: McpPage; onAdded: () => Promise<void> }) {
  const [official, setOfficial] = useState("");
  const [name, setName] = useState("");
  const [url, setUrl] = useState("");
  const [signIn, setSignIn] = useState<SignIn>("oauth");
  const [header, setHeader] = useState("");
  const [token, setToken] = useState("");
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [sending, setSending] = useState(false);
  const id = useId();
  const nameProblem = connectionNameProblem(name);
  const picked = page.official.find((server) => server.id === official);

  function pick(serverId: string) {
    setOfficial(serverId);
    const server = page.official.find((s) => s.id === serverId);
    if (server === undefined) return;
    setName(server.name);
    setUrl(server.url);
    setSignIn(server.signIn);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (nameProblem !== undefined) return;
    setSending(true);
    try {
      const added = await api<McpConnection>("/api/mcp", {
        body: {
          name,
          url,
          signIn,
          ...(signIn === "header-token" && { header: header.trim() || null, token: token.trim() }),
          ...(signIn === "oauth" && clientId.trim() !== "" && { clientId: clientId.trim(), clientSecret: clientSecret.trim() || null }),
        },
      });
      showToast({
        kind: "success",
        title: `Added ${added.name}`,
        description: added.signIn === "oauth" ? "Press Connect to sign in." : "Its tools start at Ask.",
      });
      setOfficial("");
      setName("");
      setUrl("");
      setHeader("");
      setToken("");
      setClientId("");
      setClientSecret("");
      await onAdded();
    } catch (caught) {
      showToast({ kind: "error", title: "Couldn't add the connection", description: problem(caught) });
    } finally {
      setSending(false);
    }
  }

  return (
    <form aria-labelledby={`${id}-title`} className="flex flex-col gap-4 rounded-xl border border-border-subtle bg-card p-4" onSubmit={(event) => void submit(event)}>
      <h3 id={`${id}-title`} className="m-0 text-sm font-semibold">
        Add MCP server
      </h3>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${id}-official`}>Official server</Label>
        <select id={`${id}-official`} value={official} onChange={(event) => pick(event.target.value)} className={SELECT_CLASSES}>
          <option value="">Another server: paste its address</option>
          {page.official.map((server) => (
            <option key={server.id} value={server.id}>
              {server.vendor}
            </option>
          ))}
        </select>
        {picked !== undefined && <span className="text-xs text-muted-foreground">{picked.note}</span>}
      </div>
      <Label>
        Name
        <Input
          name="connection-name"
          autoComplete="off"
          spellCheck={false}
          placeholder="linear"
          required
          className="font-mono"
          value={name}
          onChange={(event) => setName(event.target.value)}
          aria-invalid={nameProblem !== undefined || undefined}
        />
        {nameProblem !== undefined && <span className="font-normal text-failed">{nameProblem}</span>}
      </Label>
      <div className="flex flex-col gap-1.5">
        <Label htmlFor={`${id}-url`}>Address</Label>
        <Input
          id={`${id}-url`}
          aria-describedby={`${id}-url-help`}
          name="connection-url"
          type="url"
          autoComplete="off"
          spellCheck={false}
          placeholder="https://mcp.example.com/mcp"
          required
          className="font-mono"
          value={url}
          onChange={(event) => setUrl(event.target.value)}
        />
        <span id={`${id}-url-help`} className="text-xs text-muted-foreground">
          An HTTPS address on the public internet (streamable HTTP).
        </span>
      </div>
      <div className="flex flex-col gap-1.5">
        <span id={`${id}-sign-in`} className="text-xs font-medium text-muted-foreground">
          Sign-in
        </span>
        <SegmentedControl
          labelledBy={`${id}-sign-in`}
          value={signIn}
          onChange={setSignIn}
          choices={[
            { value: "oauth", label: SIGN_IN_LABELS.oauth },
            { value: "header-token", label: SIGN_IN_LABELS["header-token"] },
            { value: "none", label: SIGN_IN_LABELS.none },
          ]}
        />
      </div>
      {signIn === "header-token" && (
        <>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${id}-header`}>Header</Label>
            <Input id={`${id}-header`} aria-describedby={`${id}-header-help`} name="connection-header" autoComplete="off" spellCheck={false} placeholder="Authorization" className="font-mono" value={header} onChange={(event) => setHeader(event.target.value)} />
            <span id={`${id}-header-help`} className="text-xs text-muted-foreground">
              Left empty, the token goes as Authorization: Bearer.
            </span>
          </div>
          <Label>
            Token
            <Input name="connection-token" type="password" autoComplete="off" required value={token} onChange={(event) => setToken(event.target.value)} />
          </Label>
        </>
      )}
      {signIn === "oauth" && (
        <>
          <p className="m-0 text-xs text-muted-foreground">
            Most servers register qbot by themselves. If this one doesn&apos;t, make an OAuth client with the redirect URL{" "}
            <code className="font-mono break-all text-foreground">{page.redirectUri}</code> and paste its ID and secret.
          </p>
          <Label>
            Client ID (optional)
            <Input name="connection-client-id" autoComplete="off" spellCheck={false} className="font-mono" value={clientId} onChange={(event) => setClientId(event.target.value)} />
          </Label>
          {clientId.trim() !== "" && (
            <Label>
              Client secret (optional)
              <Input name="connection-client-secret" type="password" autoComplete="off" value={clientSecret} onChange={(event) => setClientSecret(event.target.value)} />
            </Label>
          )}
        </>
      )}
      <Button type="submit" className="self-start" disabled={sending}>
        Add
      </Button>
    </form>
  );
}

export const section: SettingsSection = { id: "connections", title: "Connections", order: 15, Component: Connections };
