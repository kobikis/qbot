import { useCallback, useEffect, useState } from "react";
import { Link } from "react-router";
import { Button } from "@/components/ui/button";
import { api, problem } from "@/lib/api";
import { cn } from "@/lib/utils";
import type { SettingsSection } from "../sections";
import { accountLine, chainLine, type SerpApiAccount, type ShoppingView } from "../shopping";

/**
 * Settings → Shopping (qbot#49): where qbot finds the cheapest offers. Google Flights, Hotels and
 * Shopping come through SerpApi with the Owner's key (saved in Settings → Secrets as
 * `serpapi-api-key`); the supermarket chains' own price files are fetched daily once turned on.
 */
export function Shopping() {
  const [view, setView] = useState<ShoppingView>();
  const [loadError, setLoadError] = useState<string>();
  const [error, setError] = useState<string>();
  const [account, setAccount] = useState<string>();
  const [busy, setBusy] = useState(false);

  const load = useCallback(async () => {
    try {
      setView(await api<ShoppingView>("/api/shopping"));
      setLoadError(undefined);
    } catch (caught) {
      setLoadError(problem(caught));
    }
  }, []);
  useEffect(() => void load(), [load]);

  // While a chain is still being fetched, look again now and then.
  const fetching = view?.groceries.chains.some((chain) => chain.updatedAt === null && chain.problem === null) ?? false;
  useEffect(() => {
    if (!fetching) return;
    const timer = setInterval(() => void load(), 3000);
    return () => clearInterval(timer);
  }, [fetching, load]);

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

  const check = () => run(async () => setAccount(accountLine(await api<SerpApiAccount>("/api/shopping/serpapi/check", { method: "POST", body: {} }))));
  const setGroceries = (on: boolean) => run(async () => setView(await api<ShoppingView>("/api/shopping/groceries", { method: "PUT", body: { on } })));
  const refresh = () => run(async () => setView(await api<ShoppingView>("/api/shopping/groceries/refresh", { method: "POST", body: {} })));

  if (loadError !== undefined) return <p className="m-0 text-sm text-failed">Couldn&apos;t read Shopping&apos;s settings: {loadError}</p>;
  if (view === undefined) return <p className="m-0 text-sm text-muted-foreground">Reading Shopping&apos;s settings…</p>;
  const on = view.groceries.on;
  return (
    <div className="flex flex-col gap-5">
      <p className="m-0 text-sm text-muted-foreground">
        Ask for the cheapest of anything (groceries, a product, flights, a hotel, a car) and qbot chooses the sellers, searches and answers with the 5 cheapest of each, with links. It never buys,
        books or pays.
      </p>

      <section className="flex flex-col gap-2" aria-label="Google results">
        <h3 className="m-0 text-sm font-medium">Google Flights, Hotels and Shopping</h3>
        <p className="m-0 text-xs text-muted-foreground">
          Through SerpApi, with your key: save it in <Link to="/settings/secrets">Settings → Secrets</Link> as <code>serpapi-api-key</code>. Without it, qbot searches the web instead.
        </p>
        <p className="m-0 text-sm" data-testid="serpapi-status">
          {view.serpapiSaved ? "Your SerpApi key is saved." : "No SerpApi key yet."}
          {account !== undefined && ` ${account}`}
        </p>
        {view.serpapiSaved && (
          <div>
            <Button type="button" variant="outline" onClick={() => void check()} disabled={busy}>
              Check the key
            </Button>
          </div>
        )}
      </section>

      <section className="flex flex-col gap-2" aria-label="Grocery prices">
        <div className="flex items-center justify-between gap-4 rounded-xl border border-border-subtle bg-card px-3.5 py-3">
          <div className="flex flex-col gap-0.5">
            <span id="groceries-label" className="text-sm font-medium">
              Supermarket prices
            </span>
            <span id="groceries-description" className="text-xs text-muted-foreground">
              {on
                ? "qbot fetches each chain's public price file daily (shelf prices, one store per chain) and prices your baskets with it."
                : "Off: qbot fetches nothing. Turn it on to price groceries at every chain from their own price files."}
            </span>
          </div>
          <button
            type="button"
            role="switch"
            aria-checked={on}
            aria-labelledby="groceries-label"
            aria-describedby="groceries-description"
            disabled={busy}
            onClick={() => void setGroceries(!on)}
            className={cn(
              "relative inline-flex h-5 w-9 flex-none items-center rounded-full border border-border transition-colors outline-none focus-visible:ring-[3px] focus-visible:ring-ring/50 disabled:opacity-50",
              on ? "bg-primary" : "bg-muted",
            )}
          >
            <span aria-hidden className={cn("block size-4 rounded-full bg-background shadow-sm transition-transform", on ? "translate-x-4" : "translate-x-0.5")} />
          </button>
        </div>
        {on && (
          <>
            <ul className="m-0 flex list-none flex-col gap-1 p-0 text-sm" data-testid="grocery-chains">
              {view.groceries.chains.map((chain) => (
                <li key={chain.id} className={chain.problem === null ? undefined : "text-failed"}>
                  {chainLine(chain)}
                </li>
              ))}
            </ul>
            <div>
              <Button type="button" variant="outline" onClick={() => void refresh()} disabled={busy || fetching}>
                Fetch again now
              </Button>
            </div>
          </>
        )}
      </section>
      {error !== undefined && <p className="m-0 text-sm text-failed">{error}</p>}
    </div>
  );
}

export const section: SettingsSection = { id: "shopping", title: "Shopping", order: 50, Component: Shopping };
