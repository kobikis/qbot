import { useEffect, useState } from "react";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { cn } from "@/lib/utils";
import type { SettingsSection } from "../sections";

type BrowserSetting = { readonly enabled: boolean };

/**
 * Settings → Browser (qbot#57, ADR-0007): one switch, off until the Owner turns it on. With it on,
 * every Task (Schedules' and Watches' too) may open public https:// pages in qbot's own Browser,
 * signed in nowhere, which reads and fills in search forms but never submits, and answers with links.
 */
export function BrowserSettings() {
  const [enabled, setEnabled] = useState<boolean | undefined>(undefined);
  const [error, setError] = useState<string | undefined>(undefined);
  const [sending, setSending] = useState(false);

  useEffect(() => {
    let current = true;
    api<BrowserSetting>("/api/browser").then(
      (setting) => current && setEnabled(setting.enabled),
      (caught: unknown) => current && setError(problem(caught)),
    );
    return () => {
      current = false;
    };
  }, []);

  const change = async (value: boolean) => {
    setSending(true);
    try {
      const setting = await api<BrowserSetting>("/api/browser", { method: "PUT", body: { enabled: value } });
      setEnabled(setting.enabled);
    } catch (caught) {
      showToast({ kind: "error", title: "Couldn't change the Browser", description: problem(caught) });
    } finally {
      setSending(false);
    }
  };

  const on = enabled === true;
  return (
    <div className="flex min-w-0 flex-col gap-4">
      <p className="m-0 text-sm text-muted-foreground">
        qbot&apos;s own Browser runs a site&apos;s scripts and fills in its search forms (a hotel stay, a fare, a product page) for pages a plain fetch
        can&apos;t read. It is signed in nowhere and runs in a locked-down container of its own that reaches public https:// sites only. It never submits
        anything for you: it answers with links you open to finish there. Each Task gets a fresh browser, and nothing is kept after it ends.
      </p>
      <div className="flex items-center justify-between gap-4 rounded-xl border border-border-subtle bg-card px-3.5 py-3">
        <div className="flex flex-col gap-0.5">
          <span id="browser-switch-label" className="text-sm font-medium">
            Use the Browser
          </span>
          <span id="browser-switch-description" className="text-xs text-muted-foreground">
            {on
              ? "On: Tasks, Schedules' and Watches' too, may open public pages. It closes after a private read: a new Conversation opens it again."
              : "Off: qbot answers without it."}
          </span>
        </div>
        <button
          type="button"
          role="switch"
          aria-checked={on}
          aria-labelledby="browser-switch-label"
          aria-describedby="browser-switch-description"
          disabled={enabled === undefined || sending}
          onClick={() => void change(!on)}
          className={cn(
            "relative inline-flex h-5 w-9 flex-none items-center rounded-full border border-border transition-colors outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-50",
            on ? "bg-primary" : "bg-muted",
          )}
        >
          <span aria-hidden className={cn("block size-4 rounded-full bg-background shadow-sm transition-transform", on ? "translate-x-4" : "translate-x-0.5")} />
        </button>
      </div>
      {error !== undefined && (
        <p role="alert" className="m-0 rounded-xl border border-failed/40 px-4 py-3 text-sm text-failed">
          Couldn&apos;t read the Browser&apos;s setting: {error}
        </p>
      )}
    </div>
  );
}

export const section: SettingsSection = { id: "browser", title: "Browser", order: 25, Component: BrowserSettings };
