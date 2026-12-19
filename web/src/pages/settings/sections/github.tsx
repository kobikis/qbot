import { ExternalLink } from "lucide-react";
import {
  useCallback,
  useEffect,
  useId,
  useState,
  type FormEvent,
  type ReactNode,
} from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { cn } from "@/lib/utils";
import type { SettingsSection } from "../sections";

interface Row {
  readonly label: string;
  readonly value: string;
}

/** Settings → GitHub as the API sends it (qbot.github.routes.GitHubView): words, never a token. */
export interface GitHubView {
  readonly state: "not-connected" | "connected" | "needs-attention";
  readonly problem: string | null;
  readonly rows: readonly Row[];
  readonly notifications: boolean;
}

interface Change {
  readonly message: string;
  readonly github: GitHubView;
}

/** Where the Owner makes a fine-grained personal access token. */
export const GITHUB_TOKEN_PAGE =
  "https://github.com/settings/personal-access-tokens/new";
const GITHUB_TOKEN_GUIDE =
  "https://docs.github.com/en/authentication/keeping-your-account-and-data-secure/managing-your-personal-access-tokens#creating-a-fine-grained-personal-access-token";
/** A classic token with only the notifications scope ticked. */
export const GITHUB_NOTIFICATIONS_TOKEN_PAGE =
  "https://github.com/settings/tokens/new?scopes=notifications&description=qbot%20notifications";

/** The repository permissions to give the token, as GitHub's token page names them. Write is for comments and issues the Owner approves. */
export const GITHUB_PERMISSIONS = [
  { name: "Issues", access: "Read and write" },
  { name: "Pull requests", access: "Read and write" },
  { name: "Contents", access: "Read-only" },
  { name: "Actions", access: "Read-only" },
  { name: "Commit statuses", access: "Read-only" },
  { name: "Metadata", access: "Read-only" },
] as const;

const STATE_WORDS: Record<GitHubView["state"], string> = {
  "not-connected": "Not connected",
  connected: "Connected",
  "needs-attention": "Needs attention",
};

function Hint({ id, children }: { id?: string; children: ReactNode }) {
  return (
    <p
      id={id}
      className="m-0 max-w-[560px] text-xs leading-relaxed text-muted-foreground"
    >
      {children}
    </p>
  );
}

function Step({
  number,
  title,
  children,
}: {
  number: number;
  title: string;
  children: ReactNode;
}) {
  return (
    <li className="flex flex-col gap-2.5">
      <h3 className="m-0 text-sm font-semibold">
        <span className="mr-2 text-muted-foreground">{number}.</span>
        {title}
      </h3>
      {children}
    </li>
  );
}

function Rows({ label, rows }: { label: string; rows: readonly Row[] }) {
  return (
    <dl
      aria-label={label}
      className="m-0 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1 text-xs"
    >
      {rows.map((row) => (
        <div key={row.label} className="contents">
          <dt className="text-muted-foreground">{row.label}</dt>
          <dd className="m-0 break-words">{row.value}</dd>
        </div>
      ))}
    </dl>
  );
}

function LinkButton({ href, children }: { href: string; children: ReactNode }) {
  return (
    <a
      href={href}
      target="_blank"
      rel="noreferrer"
      className="inline-flex h-8 items-center gap-1.5 rounded-lg border border-border bg-background px-3 text-sm font-medium text-foreground no-underline hover:bg-accent"
    >
      {children}
      <ExternalLink aria-hidden className="size-3.5" />
    </a>
  );
}

/**
 * Settings → GitHub, ported from software-factory's GitHub card: walks the Owner through making a
 * fine-grained token with exactly the permissions asked, checks a pasted token with GitHub (whose
 * it is, which repos, what it can read), connects and disconnects; once connected, it takes an
 * optional notifications token. The tokens go into the Keychain, and only the gateway reads them.
 */
export function GitHubSettings() {
  const [github, setGitHub] = useState<GitHubView>();
  const [loadError, setLoadError] = useState<string>();
  const load = useCallback(async () => {
    try {
      setGitHub(await api<GitHubView>("/api/github"));
      setLoadError(undefined);
    } catch (caught) {
      setLoadError(problem(caught));
    }
  }, []);
  useEffect(() => void load(), [load]);

  if (loadError !== undefined) {
    return (
      <p role="alert" className="m-0 text-sm text-failed">
        Couldn&apos;t load GitHub&apos;s settings: {loadError}
      </p>
    );
  }
  if (github === undefined) return null;
  const connected = github.state !== "not-connected";
  return (
    <div className="flex w-full min-w-0 flex-col gap-5">
      <Hint>
        Lets qbot search and read your issues and pull requests on GitHub, with
        a token of its own that qbot&apos;s gateway holds. It can&apos;t write
        anything itself.
      </Hint>
      <p className="m-0 text-sm">
        <span
          data-testid="github-state"
          className={cn(
            "font-medium",
            github.state === "connected" && "text-done",
            github.state === "needs-attention" && "text-needs-you",
          )}
        >
          {STATE_WORDS[github.state]}
        </span>
      </p>
      {github.problem !== null && (
        <p role="alert" className="m-0 max-w-[560px] text-sm text-needs-you">
          {github.problem}
        </p>
      )}
      {connected && (
        <>
          <Rows label="GitHub connection" rows={github.rows} />
          <Disconnect onChanged={setGitHub} />
        </>
      )}
      {github.state !== "connected" && (
        <ConnectGitHub again={connected} onChanged={setGitHub} />
      )}
      {connected && (
        <Notifications connected={github.notifications} onChanged={setGitHub} />
      )}
    </div>
  );
}

/** The steps to connect GitHub: make a fine-grained token, paste and check it, connect. */
function ConnectGitHub({
  again,
  onChanged,
}: {
  again: boolean;
  onChanged: (github: GitHubView) => void;
}) {
  const id = useId();
  const [token, setToken] = useState("");
  const [found, setFound] = useState<readonly Row[]>();
  const [tokenProblem, setTokenProblem] = useState<string>();
  const [busy, setBusy] = useState<"checking" | "connecting">();

  async function check(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy("checking");
    setTokenProblem(undefined);
    try {
      setFound(
        (await api<{ rows: Row[] }>("/api/github/check", { body: { token } }))
          .rows,
      );
    } catch (caught) {
      setFound(undefined);
      setTokenProblem(problem(caught));
    } finally {
      setBusy(undefined);
    }
  }

  async function connect() {
    setBusy("connecting");
    setTokenProblem(undefined);
    try {
      const change = await api<Change>("/api/github", { body: { token } });
      setToken("");
      setFound(undefined);
      onChanged(change.github);
      showToast({
        kind: "success",
        title: "GitHub connected",
        description: change.message,
      });
    } catch (caught) {
      setFound(undefined);
      setTokenProblem(problem(caught));
    } finally {
      setBusy(undefined);
    }
  }

  return (
    <section
      aria-label={again ? "Connect GitHub again" : "Connect GitHub"}
      className="flex flex-col gap-3 border-t border-border-subtle pt-4"
    >
      {again && <Hint>Paste a token again to replace the stored one.</Hint>}
      <ol className="m-0 flex list-none flex-col gap-5 p-0">
        <Step number={1} title="Make a fine-grained token">
          <Hint>
            On GitHub, make a fine-grained personal access token for qbot alone.
            Under Repository access, pick Only select repositories and choose
            the repos it should read. Under Repository permissions, set exactly
            these, and nothing else:
          </Hint>
          <ul
            aria-label="Permissions to set"
            className="m-0 flex max-w-[480px] list-none flex-col gap-1 rounded-lg border border-border-subtle p-3 text-xs"
          >
            {GITHUB_PERMISSIONS.map((permission) => (
              <li key={permission.name} className="flex justify-between gap-3">
                <span>{permission.name}</span>
                <span className="text-muted-foreground">
                  {permission.access}
                </span>
              </li>
            ))}
          </ul>
          <Hint>
            qbot uses this token only for the reads listed above and for
            comments and issues you approve; give it no more than these
            permissions.
          </Hint>
          <div className="flex flex-wrap items-center gap-2.5">
            <LinkButton href={GITHUB_TOKEN_PAGE}>
              Make a token on GitHub
            </LinkButton>
            <a
              href={GITHUB_TOKEN_GUIDE}
              target="_blank"
              rel="noreferrer"
              className="text-xs text-link hover:underline"
            >
              GitHub&apos;s guide to fine-grained tokens
            </a>
          </div>
        </Step>

        <Step number={2} title="Paste it">
          <form
            onSubmit={(event) => void check(event)}
            aria-label="GitHub token"
            className="flex max-w-[480px] flex-col gap-3"
          >
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`${id}-token`}>Fine-grained token</Label>
              <Input
                id={`${id}-token`}
                type="password"
                autoComplete="off"
                spellCheck={false}
                placeholder="github_pat_…"
                value={token}
                aria-invalid={tokenProblem !== undefined}
                aria-describedby={
                  tokenProblem !== undefined ? `${id}-problem` : `${id}-hint`
                }
                onChange={(event) => {
                  setToken(event.target.value);
                  setFound(undefined);
                  setTokenProblem(undefined);
                }}
                className="font-mono"
              />
              {tokenProblem !== undefined ? (
                <p
                  id={`${id}-problem`}
                  role="alert"
                  className="m-0 text-xs leading-relaxed text-failed"
                >
                  {tokenProblem}
                </p>
              ) : (
                <Hint id={`${id}-hint`}>It starts with github_pat_</Hint>
              )}
            </div>
            <div>
              <Button
                type="submit"
                variant="outline"
                size="sm"
                disabled={busy !== undefined || token.trim() === ""}
              >
                {busy === "checking" ? "Checking…" : "Check token"}
              </Button>
            </div>
            <Hint>
              qbot asks GitHub whose token this is and what it can do before it
              saves anything. A saved token goes into this Mac&apos;s Keychain,
              only qbot&apos;s gateway gets it, and it never shows again.
            </Hint>
          </form>
        </Step>

        {found !== undefined && (
          <Step number={3} title="Connect">
            <div role="status" aria-label="What GitHub says">
              <Rows label="What GitHub says" rows={found} />
            </div>
            <div>
              <Button
                type="button"
                size="sm"
                disabled={busy !== undefined}
                onClick={() => void connect()}
              >
                {busy === "connecting" ? "Connecting…" : "Connect GitHub"}
              </Button>
            </div>
          </Step>
        )}
      </ol>
    </section>
  );
}

/** Disconnect, once the Owner confirms: deletes both tokens. */
function Disconnect({
  onChanged,
}: {
  onChanged: (github: GitHubView) => void;
}) {
  const [asking, setAsking] = useState(false);
  const [busy, setBusy] = useState(false);

  async function disconnect() {
    setBusy(true);
    try {
      const change = await api<Change>("/api/github", { method: "DELETE" });
      setAsking(false);
      onChanged(change.github);
      showToast({
        kind: "success",
        title: "GitHub disconnected",
        description: change.message,
      });
    } catch (caught) {
      showToast({
        kind: "error",
        title: "GitHub didn't disconnect",
        description: problem(caught),
      });
    } finally {
      setBusy(false);
    }
  }

  if (!asking) {
    return (
      <div>
        <Button
          type="button"
          variant="outline"
          size="sm"
          onClick={() => setAsking(true)}
        >
          Disconnect…
        </Button>
      </div>
    );
  }
  return (
    <div
      role="group"
      aria-label="Disconnect GitHub?"
      className="flex max-w-[560px] flex-col gap-2.5 rounded-xl border border-failed/40 px-3.5 py-3 text-sm"
    >
      <p className="m-0">
        Disconnect GitHub? qbot deletes its GitHub tokens from the Keychain. The
        token itself stays on GitHub until you delete it there.
      </p>
      <div className="flex gap-2">
        <Button
          type="button"
          variant="destructive"
          size="sm"
          disabled={busy}
          onClick={() => void disconnect()}
        >
          Disconnect GitHub
        </Button>
        <Button
          type="button"
          variant="outline"
          size="sm"
          disabled={busy}
          onClick={() => setAsking(false)}
        >
          Cancel
        </Button>
      </div>
    </div>
  );
}

/**
 * The optional notifications token: GitHub's notifications API takes classic tokens only, so it is a
 * second token with nothing but the `notifications` scope. qbot checks it with GitHub before saving it.
 */
function Notifications({
  connected,
  onChanged,
}: {
  connected: boolean;
  onChanged: (github: GitHubView) => void;
}) {
  const id = useId();
  const [token, setToken] = useState("");
  const [tokenProblem, setTokenProblem] = useState<string>();
  const [busy, setBusy] = useState(false);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setBusy(true);
    setTokenProblem(undefined);
    try {
      const change = await api<Change>("/api/github/notifications", {
        body: { token },
      });
      setToken("");
      onChanged(change.github);
      showToast({
        kind: "success",
        title: "Notifications connected",
        description: change.message,
      });
    } catch (caught) {
      setTokenProblem(problem(caught));
    } finally {
      setBusy(false);
    }
  }

  async function remove() {
    setBusy(true);
    try {
      const change = await api<Change>("/api/github/notifications", {
        method: "DELETE",
      });
      onChanged(change.github);
      showToast({
        kind: "success",
        title: "Notifications disconnected",
        description: change.message,
      });
    } catch (caught) {
      showToast({
        kind: "error",
        title: "The notifications token wasn't removed",
        description: problem(caught),
      });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section
      aria-label="GitHub notifications"
      className="flex flex-col gap-3 border-t border-border-subtle pt-4"
    >
      <h3 className="m-0 text-sm font-semibold">Notifications (optional)</h3>
      {connected ? (
        <>
          <Hint>
            qbot reads your unread notifications when you ask: review requests,
            mentions and the rest.
          </Hint>
          <div>
            <Button
              type="button"
              variant="outline"
              size="sm"
              disabled={busy}
              onClick={() => void remove()}
            >
              Remove notifications token
            </Button>
          </div>
        </>
      ) : (
        <>
          <Hint>
            Notifications aren&apos;t connected. To have qbot tell you about
            review requests and mentions, add a second token: GitHub&apos;s
            notifications API takes classic tokens only, so make a classic token
            with only the notifications scope ticked, nothing else.
          </Hint>
          <div>
            <LinkButton href={GITHUB_NOTIFICATIONS_TOKEN_PAGE}>
              Make a classic token on GitHub
            </LinkButton>
          </div>
          <form
            onSubmit={(event) => void save(event)}
            aria-label="Notifications token"
            className="flex max-w-[480px] flex-col gap-3"
          >
            <div className="flex flex-col gap-1.5">
              <Label htmlFor={`${id}-token`}>
                Classic token, notifications scope only
              </Label>
              <Input
                id={`${id}-token`}
                type="password"
                autoComplete="off"
                spellCheck={false}
                placeholder="ghp_…"
                value={token}
                aria-invalid={tokenProblem !== undefined}
                aria-describedby={
                  tokenProblem !== undefined ? `${id}-problem` : `${id}-hint`
                }
                onChange={(event) => {
                  setToken(event.target.value);
                  setTokenProblem(undefined);
                }}
                className="font-mono"
              />
              {tokenProblem !== undefined ? (
                <p
                  id={`${id}-problem`}
                  role="alert"
                  className="m-0 text-xs leading-relaxed text-failed"
                >
                  {tokenProblem}
                </p>
              ) : (
                <Hint id={`${id}-hint`}>
                  It starts with ghp_. qbot checks it with GitHub before saving
                  it, and only qbot&apos;s gateway gets it.
                </Hint>
              )}
            </div>
            <div>
              <Button
                type="submit"
                variant="outline"
                size="sm"
                disabled={busy || token.trim() === ""}
              >
                {busy ? "Checking…" : "Check and save"}
              </Button>
            </div>
          </form>
        </>
      )}
    </section>
  );
}

export const section: SettingsSection = {
  id: "github",
  title: "GitHub",
  order: 40,
  Component: GitHubSettings,
};
