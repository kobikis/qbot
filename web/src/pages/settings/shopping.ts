/** Settings → Shopping's words (qbot#49), kept apart from the section so they can be tested. */

/** What /api/shopping answers (qbot.shopping.routes.ShoppingView). */
export interface ShoppingView {
  readonly serpapiSaved: boolean;
  readonly groceries: { readonly on: boolean; readonly chains: readonly ChainView[] };
}

export interface ChainView {
  readonly id: string;
  readonly name: string;
  readonly storeName: string | null;
  readonly items: number;
  readonly updatedAt: string | null;
  readonly problem: string | null;
}

/** What /api/shopping/serpapi/check answers. */
export interface SerpApiAccount {
  readonly plan: string;
  readonly searchesLeft: number | null;
}

/** One chain's line: "Rami Levy: 14,277 prices, Store 036, updated 21 Dec, 18:00." */
export function chainLine(chain: ChainView, timeZone?: string): string {
  if (chain.updatedAt === null) return chain.problem === null ? `${chain.name}: fetching…` : `${chain.name}: couldn't fetch: ${chain.problem}`;
  const when = new Date(chain.updatedAt).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit", timeZone });
  const store = chain.storeName === null ? "" : `, ${chain.storeName}`;
  const line = `${chain.name}: ${chain.items.toLocaleString("en-US")} prices${store}, updated ${when}.`;
  return chain.problem === null ? line : `${line} The last fetch failed: ${chain.problem}`;
}

/** "Free Plan: 97 searches left this month." */
export function accountLine(account: SerpApiAccount): string {
  if (account.searchesLeft === null) return `${account.plan}.`;
  return `${account.plan}: ${account.searchesLeft.toLocaleString("en-US")} search${account.searchesLeft === 1 ? "" : "es"} left this month.`;
}
