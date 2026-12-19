import { KeyRound } from "lucide-react";
import { useCallback, useEffect, useState, type FormEvent } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import type { SettingsSection } from "../sections";

interface SecretInfo {
  readonly name: string;
  readonly updatedAt: string;
}

const NAME = /^[a-z0-9][a-z0-9-]{0,62}$/;

function savedOn(updatedAt: string): string {
  return new Date(updatedAt).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
}

/** Settings → Secrets: the names saved in the Keychain, and a form to paste a value. */
export function Secrets() {
  const [secrets, setSecrets] = useState<readonly SecretInfo[]>();
  const [loadError, setLoadError] = useState<string>();
  const load = useCallback(async () => {
    try {
      setSecrets(await api<SecretInfo[]>("/api/secrets"));
      setLoadError(undefined);
    } catch (caught) {
      setLoadError(problem(caught));
    }
  }, []);
  useEffect(() => void load(), [load]);

  return (
    <div className="flex flex-col gap-6">
      <p className="m-0 text-sm text-muted-foreground">
        qbot keeps these in this Mac&apos;s Keychain, under the service <code className="font-mono text-xs text-foreground">qbot</code>. Paste a
        value to save it: qbot never shows it again.
      </p>
      {loadError !== undefined && (
        <p role="alert" className="m-0 text-sm text-failed">
          Couldn&apos;t list the secrets: {loadError}
        </p>
      )}
      {secrets !== undefined &&
        (secrets.length === 0 ? (
          <p className="m-0 text-sm text-muted-foreground">No secrets yet.</p>
        ) : (
          <ul aria-label="Saved secrets" className="m-0 flex list-none flex-col divide-y divide-border-subtle rounded-xl border border-border p-0">
            {secrets.map((secret) => (
              <SecretRow key={secret.name} secret={secret} onChanged={load} />
            ))}
          </ul>
        ))}
      <AddSecret onSaved={load} />
    </div>
  );
}

function SecretRow({ secret, onChanged }: { secret: SecretInfo; onChanged: () => Promise<void> }) {
  const [mode, setMode] = useState<"view" | "replace" | "delete">("view");
  const [value, setValue] = useState("");

  async function replace(event: FormEvent) {
    event.preventDefault();
    if (await save(secret.name, value)) {
      setValue("");
      setMode("view");
      await onChanged();
    }
  }

  async function remove() {
    try {
      await api<undefined>(`/api/secrets/${secret.name}`, { method: "DELETE" });
      showToast({ kind: "success", title: "Secret deleted" });
      await onChanged();
    } catch (caught) {
      showToast({ kind: "error", title: "Couldn't delete the secret", description: problem(caught) });
    }
  }

  return (
    <li aria-label={secret.name} className="flex flex-col gap-3 px-4 py-3">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div className="flex min-w-0 items-center gap-2.5">
          <KeyRound aria-hidden className="size-4 shrink-0 text-muted-foreground" />
          <span className="truncate font-mono text-sm">{secret.name}</span>
          <span className="text-xs text-muted-foreground">Saved {savedOn(secret.updatedAt)}</span>
        </div>
        {mode === "view" && (
          <div className="flex gap-2">
            <Button size="sm" variant="outline" onClick={() => setMode("replace")}>
              Replace
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setMode("delete")}>
              Delete
            </Button>
          </div>
        )}
        {mode === "delete" && (
          <div className="flex items-center gap-2">
            <span className="text-sm">Delete {secret.name}?</span>
            <Button size="sm" variant="destructive" onClick={() => void remove()}>
              Delete
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setMode("view")}>
              Cancel
            </Button>
          </div>
        )}
      </div>
      {mode === "replace" && (
        <form className="flex flex-wrap items-end gap-2" onSubmit={(event) => void replace(event)}>
          <Label className="min-w-0 flex-1">
            New value for {secret.name}
            <Input type="password" autoComplete="off" required autoFocus value={value} onChange={(event) => setValue(event.target.value)} />
          </Label>
          <Button type="submit" size="sm">
            Save
          </Button>
          <Button type="button" size="sm" variant="ghost" onClick={() => setMode("view")}>
            Cancel
          </Button>
        </form>
      )}
    </li>
  );
}

/** Saves a pasted value (trimmed, as pasting often adds a newline). Toasts the outcome. */
async function save(name: string, pasted: string): Promise<boolean> {
  try {
    await api<SecretInfo>(`/api/secrets/${name}`, { method: "PUT", body: { value: pasted.trim() } });
    showToast({ kind: "success", title: "Secret saved" });
    return true;
  } catch (caught) {
    showToast({ kind: "error", title: "Couldn't save the secret", description: problem(caught) });
    return false;
  }
}

function AddSecret({ onSaved }: { onSaved: () => Promise<void> }) {
  const [name, setName] = useState("");
  const [value, setValue] = useState("");
  const nameProblem = name !== "" && !NAME.test(name) ? "Lowercase letters, digits and dashes, like anthropic-api-key." : undefined;

  async function submit(event: FormEvent) {
    event.preventDefault();
    if (nameProblem !== undefined) return;
    if (await save(name, value)) {
      setName("");
      setValue("");
      await onSaved();
    }
  }

  return (
    <form aria-labelledby="add-secret" className="flex flex-col gap-4 rounded-xl border border-border-subtle bg-card p-4" onSubmit={(event) => void submit(event)}>
      <h3 id="add-secret" className="m-0 text-sm font-semibold">
        Add a secret
      </h3>
      <Label>
        Name
        <Input
          name="secret-name"
          autoComplete="off"
          spellCheck={false}
          placeholder="anthropic-api-key"
          required
          className="font-mono"
          value={name}
          onChange={(event) => setName(event.target.value)}
          aria-invalid={nameProblem !== undefined || undefined}
          aria-describedby={nameProblem !== undefined ? "secret-name-problem" : undefined}
        />
        {nameProblem !== undefined && (
          <span id="secret-name-problem" className="font-normal text-failed">
            {nameProblem}
          </span>
        )}
      </Label>
      <Label>
        Value
        <Input type="password" name="secret-value" autoComplete="off" required value={value} onChange={(event) => setValue(event.target.value)} />
      </Label>
      <Button type="submit" className="self-start">
        Save
      </Button>
    </form>
  );
}

export const section: SettingsSection = { id: "secrets", title: "Secrets", order: 10, Component: Secrets };
