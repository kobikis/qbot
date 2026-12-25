import { useCallback, useEffect, useId, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { SegmentedControl } from "@/components/ui/segmented-control";
import { api, problem } from "@/lib/api";
import { showToast } from "@/lib/toast";
import { cn } from "@/lib/utils";
import type { SettingsSection } from "../sections";

type Provider = "anthropic" | "ollama";

interface ClaudeModel {
  readonly id: string;
  readonly label: string;
  readonly note: string;
}

/** Settings → Model as the API sends it (qbot.model.routes.ModelView). Never the key itself. */
export interface ModelView {
  readonly provider: Provider;
  readonly routineModel: string;
  readonly harderModel: string;
  readonly taskBudgetUsd: number;
  readonly monthlyLimitUsd: number;
  /** What the Tasks started this month cost, from the 1st in the Owner's time zone. */
  readonly monthSpentUsd: number;
  readonly ollamaUrl: string;
  readonly ollamaModel: string | null;
  readonly keySaved: boolean;
  readonly keyCheck: { readonly works: boolean; readonly at: string } | null;
  readonly claudeModels: readonly ClaudeModel[];
  readonly budgetBounds: { readonly min: number; readonly max: number; readonly default: number };
  readonly monthlyLimitBounds: { readonly min: number; readonly max: number; readonly default: number };
}

const CLAUDE_CONSOLE_KEYS_URL = "https://platform.claude.com/settings/keys";

const PROVIDERS = [
  { value: "anthropic", label: "Claude", hint: "Anthropic's API, with your API key" },
  { value: "ollama", label: "Local (Ollama)", hint: "On this Mac: private and free" },
] as const satisfies readonly { value: Provider; label: string; hint: string }[];

const SELECT_CLASSES =
  "h-[34px] w-full max-w-[320px] rounded-lg border border-border bg-background px-2.5 font-mono text-sm text-foreground outline-none focus-visible:border-ring focus-visible:ring-[3px] focus-visible:ring-ring/50";

/** "$1", "$2.50". */
export function dollars(amount: number): string {
  return Number.isInteger(amount) ? `$${amount}` : `$${amount.toFixed(2)}`;
}

/** What the next Task runs on, in one line. */
export function modelSummary(model: ModelView): string {
  if (model.provider === "ollama") return `Tasks run on ${model.ollamaModel ?? "a local model"} on Ollama, on this Mac, free.`;
  const label = (id: string) => model.claudeModels.find((choice) => choice.id === id)?.label ?? id;
  return (
    `Tasks run on Claude ${label(model.routineModel)}, or ${label(model.harderModel)} for harder requests, ` +
    `up to ${dollars(model.taskBudgetUsd)} a Task and ${dollars(model.monthlyLimitUsd)} a month.`
  );
}

/** "This month: $3.27 of $10". */
export function monthSpend(model: ModelView): string {
  return `This month: $${model.monthSpentUsd.toFixed(2)} of ${dollars(model.monthlyLimitUsd)}`;
}

/** The budget as typed, if it is a number of dollars; the server checks the bounds and cents. */
export function parseBudget(value: string): number | undefined {
  return /^\s*\d+(\.\d+)?\s*$/.test(value) ? Number(value) : undefined;
}

function Hint({ id, children }: { id?: string; children: ReactNode }) {
  return (
    <p id={id} className="m-0 max-w-[560px] text-xs leading-relaxed text-muted-foreground">
      {children}
    </p>
  );
}

function Outcome({ label, result }: { label: string; result: { ok: boolean; message: string } | undefined }) {
  return (
    <p role="status" aria-label={label} className={cn("m-0 max-w-[560px] text-xs leading-relaxed", result === undefined && "sr-only")}>
      {result !== undefined && <span className={result.ok ? "text-done" : "text-failed"}>{result.message}</span>}
    </p>
  );
}

/**
 * Settings → Model, ported from software-factory's assistant-model-controls.tsx: Claude (its
 * model, the per-Task budget, and the API key, which goes to the Keychain and is never shown
 * again; Check asks Claude only when pressed) or a local model on Ollama (its address and model,
 * picked from what Check Ollama lists). A change takes effect on the next Task.
 */
export function ModelSettings() {
  const [model, setModel] = useState<ModelView>();
  const [loadError, setLoadError] = useState<string>();
  const load = useCallback(async () => {
    try {
      setModel(await api<ModelView>("/api/model"));
      setLoadError(undefined);
    } catch (caught) {
      setLoadError(problem(caught));
    }
  }, []);
  useEffect(() => void load(), [load]);

  if (loadError !== undefined) {
    return (
      <p role="alert" className="m-0 text-sm text-failed">
        Couldn&apos;t load the model settings: {loadError}
      </p>
    );
  }
  if (model === undefined) return null;
  return <ModelForm model={model} onSaved={setModel} />;
}

function ModelForm({ model, onSaved }: { model: ModelView; onSaved: (model: ModelView) => void }) {
  const id = useId();
  const [provider, setProvider] = useState<Provider>(model.provider);
  const [routineModel, setRoutineModel] = useState(model.routineModel);
  const [harderModel, setHarderModel] = useState(model.harderModel);
  const [budget, setBudget] = useState(String(model.taskBudgetUsd));
  const [budgetProblem, setBudgetProblem] = useState<string>();
  const [limit, setLimit] = useState(String(model.monthlyLimitUsd));
  const [limitProblem, setLimitProblem] = useState<string>();
  const [apiKey, setApiKey] = useState("");
  const [ollamaUrl, setOllamaUrl] = useState(model.ollamaUrl);
  const [ollamaModel, setOllamaModel] = useState(model.ollamaModel ?? "");
  const [localModels, setLocalModels] = useState<readonly string[]>([]);
  const [busy, setBusy] = useState<"save" | "check" | "remove">();
  const [keyCheck, setKeyCheck] = useState<{ ok: boolean; message: string }>();
  const [localCheck, setLocalCheck] = useState<{ ok: boolean; message: string }>();

  async function save() {
    const claude = provider === "anthropic";
    let taskBudgetUsd: number | undefined;
    let monthlyLimitUsd: number | undefined;
    if (claude) {
      taskBudgetUsd = parseBudget(budget);
      monthlyLimitUsd = parseBudget(limit);
      setBudgetProblem(taskBudgetUsd === undefined ? "The Task budget is a number of dollars, like 1 or 2.50." : undefined);
      setLimitProblem(monthlyLimitUsd === undefined ? "The monthly limit is a number of dollars, like 10 or 25.50." : undefined);
      if (taskBudgetUsd === undefined || monthlyLimitUsd === undefined) return;
    }
    setBudgetProblem(undefined);
    setLimitProblem(undefined);
    setBusy("save");
    try {
      if (claude && apiKey.trim() !== "") {
        await api<ModelView>("/api/model/key", { method: "PUT", body: { apiKey } });
        setApiKey("");
      }
      const saved = await api<ModelView>("/api/model", {
        method: "PUT",
        body: claude
          ? { provider, routineModel, harderModel, taskBudgetUsd, monthlyLimitUsd }
          : { provider, ollamaUrl: ollamaUrl.trim(), ollamaModel },
      });
      onSaved(saved);
      showToast({ kind: "success", title: "Saved: the next Task uses it." });
    } catch (caught) {
      const words = problem(caught);
      if (words.startsWith("The Task budget")) setBudgetProblem(words);
      else if (words.startsWith("The monthly limit")) setLimitProblem(words);
      else showToast({ kind: "error", title: "Couldn't save the model", description: words });
    } finally {
      setBusy(undefined);
    }
  }

  async function checkKey() {
    setBusy("check");
    setKeyCheck(undefined);
    try {
      const reply = await api<{ works: boolean; message: string }>("/api/model/check", { body: apiKey.trim() === "" ? {} : { apiKey } });
      setKeyCheck({ ok: reply.works, message: `${reply.works ? "API key works." : "API key refused."} ${reply.message}` });
    } catch (caught) {
      setKeyCheck({ ok: false, message: problem(caught) });
    } finally {
      setBusy(undefined);
    }
  }

  async function removeKey() {
    setBusy("remove");
    try {
      onSaved(await api<ModelView>("/api/model/key", { method: "DELETE" }));
      setKeyCheck(undefined);
      showToast({ kind: "success", title: "Removed the API key." });
    } catch (caught) {
      showToast({ kind: "error", title: "Couldn't remove the API key", description: problem(caught) });
    } finally {
      setBusy(undefined);
    }
  }

  async function checkOllama() {
    setBusy("check");
    setLocalCheck(undefined);
    try {
      const reply = await api<{ models: string[]; message: string }>("/api/model/ollama-check", {
        body: { ollamaUrl: ollamaUrl.trim(), ...(ollamaModel !== "" && { ollamaModel }) },
      });
      setLocalModels(reply.models);
      if (ollamaModel === "" && reply.models.length > 0) setOllamaModel(reply.models[0]!);
      setLocalCheck({ ok: true, message: reply.message });
    } catch (caught) {
      setLocalCheck({ ok: false, message: problem(caught) });
    } finally {
      setBusy(undefined);
    }
  }

  // The saved model stays a choice before Check lists Ollama's models.
  const localChoices = ollamaModel !== "" && !localModels.includes(ollamaModel) ? [ollamaModel, ...localModels] : localModels;
  const claudeChoices = model.claudeModels.map((choice) => ({ value: choice.id, label: choice.label, hint: choice.note }));

  return (
    <div className="flex w-full min-w-0 flex-col gap-5">
      <p data-testid="model-summary" className="m-0 text-sm">
        {modelSummary(model)} <span className="text-muted-foreground">A change takes effect on the next Task.</span>
      </p>

      <div className="flex flex-col gap-1.5">
        <Label id={`${id}-provider`}>Runs on</Label>
        <SegmentedControl labelledBy={`${id}-provider`} choices={PROVIDERS} value={provider} onChange={setProvider} />
      </div>

      {provider === "anthropic" ? (
        <>
          <div className="flex flex-col gap-1.5">
            <Label id={`${id}-routine`}>Routine model</Label>
            <SegmentedControl labelledBy={`${id}-routine`} choices={claudeChoices} value={routineModel} onChange={setRoutineModel} />
            <Hint>
              For most requests, every Schedule and Watch, and the reading that a harder request hands to a helper. Before each request of
              yours, qbot asks it one short question: is this routine, or does it need more reasoning?
            </Hint>
          </div>

          <div className="flex flex-col gap-1.5">
            <Label id={`${id}-harder`}>Model for harder requests</Label>
            <SegmentedControl labelledBy={`${id}-harder`} choices={claudeChoices} value={harderModel} onChange={setHarderModel} />
            <Hint>
              For requests that need multi-step planning, long writing or careful analysis, and when the question fails. Start a message with
              haiku:, sonnet: or opus: to pick the model yourself.
            </Hint>
          </div>

          <div className="flex max-w-[480px] flex-col gap-1.5">
            <Label htmlFor={`${id}-budget`}>Task budget ($)</Label>
            <Input
              id={`${id}-budget`}
              inputMode="decimal"
              autoComplete="off"
              spellCheck={false}
              value={budget}
              onChange={(event) => {
                setBudget(event.target.value);
                setBudgetProblem(undefined);
              }}
              aria-invalid={budgetProblem !== undefined}
              aria-describedby={budgetProblem !== undefined ? `${id}-budget-problem` : `${id}-budget-help`}
              className="max-w-[160px] font-mono"
            />
            {budgetProblem !== undefined ? (
              <p id={`${id}-budget-problem`} role="alert" className="m-0 text-xs leading-relaxed text-failed">
                {budgetProblem}
              </p>
            ) : (
              <Hint id={`${id}-budget-help`}>
                Each Task stops at this estimated cost: from {dollars(model.budgetBounds.min)} to {dollars(model.budgetBounds.max)}. The cost of each Task
                shows under its answer.
              </Hint>
            )}
          </div>

          <div className="flex max-w-[480px] flex-col gap-1.5">
            <Label htmlFor={`${id}-limit`}>Monthly limit ($)</Label>
            <Input
              id={`${id}-limit`}
              inputMode="decimal"
              autoComplete="off"
              spellCheck={false}
              value={limit}
              onChange={(event) => {
                setLimit(event.target.value);
                setLimitProblem(undefined);
              }}
              aria-invalid={limitProblem !== undefined}
              aria-describedby={limitProblem !== undefined ? `${id}-limit-problem` : `${id}-limit-help`}
              className="max-w-[160px] font-mono"
            />
            <p data-testid="month-spend" className="m-0 text-sm">
              {monthSpend(model)}
            </p>
            {limitProblem !== undefined ? (
              <p id={`${id}-limit-problem`} role="alert" className="m-0 text-xs leading-relaxed text-failed">
                {limitProblem}
              </p>
            ) : (
              <Hint id={`${id}-limit-help`}>
                Once this month&apos;s Tasks have cost this much, new Tasks on Claude don&apos;t start until the 1st: from{" "}
                {dollars(model.monthlyLimitBounds.min)} to {dollars(model.monthlyLimitBounds.max)}. Tasks on Ollama don&apos;t count.
              </Hint>
            )}
          </div>

          <div className="flex max-w-[480px] flex-col gap-1.5">
            <Label htmlFor={`${id}-key`}>Anthropic API key</Label>
            <Input
              id={`${id}-key`}
              type="password"
              autoComplete="off"
              spellCheck={false}
              value={apiKey}
              onChange={(event) => setApiKey(event.target.value)}
              placeholder={model.keySaved ? "Saved. Paste a new one to replace it" : "sk-ant-…"}
              aria-describedby={`${id}-key-help`}
              className="font-mono"
            />
            <Hint id={`${id}-key-help`}>
              Make a key in the{" "}
              <a href={CLAUDE_CONSOLE_KEYS_URL} target="_blank" rel="noreferrer" className="font-medium text-link underline">
                Claude Console
              </a>{" "}
              and paste it; its usage is billed to your Console account. It goes into this Mac&apos;s Keychain, only qbot&apos;s gateway uses it, and
              it is never shown again.
            </Hint>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <Button type="button" size="sm" onClick={() => void save()} disabled={busy !== undefined}>
              {busy === "save" ? "Saving…" : "Save"}
            </Button>
            <Button type="button" size="sm" variant="outline" onClick={() => void checkKey()} disabled={busy !== undefined} aria-describedby={`${id}-check-cost`}>
              {busy === "check" ? "Checking…" : "Check API key"}
            </Button>
            {model.keySaved && (
              <Button type="button" size="sm" variant="outline" onClick={() => void removeKey()} disabled={busy !== undefined}>
                {busy === "remove" ? "Removing…" : "Remove API key"}
              </Button>
            )}
          </div>
          <Hint id={`${id}-check-cost`}>
            Check sends Claude one tiny request with the API key on its cheapest model, whatever model you pick, which costs a fraction of a cent. It
            checks the key you pasted, or the saved one. Saving never checks by itself.
            {model.keyCheck !== null && (
              <>
                {" "}
                Last check of the saved key: {model.keyCheck.works ? "worked" : "refused"} on {new Date(model.keyCheck.at).toLocaleString()}.
              </>
            )}
          </Hint>
          <Outcome label="API key check" result={keyCheck} />
        </>
      ) : (
        <>
          <Hint>
            Answers are lower quality than Claude&apos;s, but what qbot reads goes only to the model on this Mac, through qbot&apos;s gateway, never to
            a model provider. Each Task costs $0.
          </Hint>
          <div className="flex max-w-[480px] flex-col gap-1.5">
            <Label htmlFor={`${id}-ollama-url`}>Ollama address</Label>
            <Input
              id={`${id}-ollama-url`}
              autoComplete="off"
              spellCheck={false}
              value={ollamaUrl}
              onChange={(event) => {
                setOllamaUrl(event.target.value);
                setLocalModels([]);
              }}
              aria-describedby={`${id}-ollama-url-help`}
              className="font-mono"
            />
            <Hint id={`${id}-ollama-url-help`}>On this Mac only: http on 127.0.0.1, localhost or [::1]. Ollama listens on http://127.0.0.1:11434.</Hint>
          </div>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor={`${id}-ollama-model`}>Local model</Label>
            <select
              id={`${id}-ollama-model`}
              value={ollamaModel}
              onChange={(event) => setOllamaModel(event.target.value)}
              aria-describedby={`${id}-ollama-model-help`}
              className={SELECT_CLASSES}
            >
              {localChoices.length === 0 && <option value="">Check Ollama to list its models</option>}
              {localChoices.map((name) => (
                <option key={name} value={name}>
                  {name}
                </option>
              ))}
            </select>
            <Hint id={`${id}-ollama-model-help`}>
              With a model that can use tools. Ollama&apos;s cloud models are refused. qbot sets the model&apos;s context size from what Ollama says of
              it, up to 32,768 tokens.
            </Hint>
          </div>
          <div className="flex flex-wrap items-center gap-2.5">
            <Button type="button" size="sm" onClick={() => void save()} disabled={busy !== undefined}>
              {busy === "save" ? "Saving…" : "Save"}
            </Button>
            <Button type="button" size="sm" variant="outline" onClick={() => void checkOllama()} disabled={busy !== undefined} aria-describedby={`${id}-local-check-cost`}>
              {busy === "check" ? "Checking…" : "Check Ollama"}
            </Button>
          </div>
          <Hint id={`${id}-local-check-cost`}>
            Check lists the models Ollama has and runs one tiny prompt on the picked model, locally and free. Saving never checks by itself.
          </Hint>
          <Outcome label="Ollama check" result={localCheck} />
        </>
      )}
    </div>
  );
}

export const section: SettingsSection = { id: "model", title: "Model", order: 20, Component: ModelSettings };
