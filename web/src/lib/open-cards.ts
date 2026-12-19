import { useCallback, useState } from "react";

/**
 * Which cards on a long list show open (qbot#40): MCP connections, their tool lists, and Skills.
 * The browser remembers each card the Owner opened or closed, keyed by its kind and name, with
 * what needed the Owner on it then (`seen`), so a card with something new for them opens anyway.
 * A card's `needs` is "" when nothing needs the Owner, else a short signature of what does.
 */
export type CardKind = "connection" | "connection-tools" | "skill";

export interface Remembered {
  readonly open: boolean;
  /** What needed the Owner when they opened or closed it ("" for nothing). */
  readonly seen: string;
}

export function openKey(kind: CardKind, name: string): string {
  return `qbot-open:${kind}:${name}`;
}

export function shownOpen(remembered: Remembered | undefined, needs: string, openByDefault: boolean): boolean {
  if (remembered === undefined) return openByDefault || needs !== "";
  if (needs !== "" && needs !== remembered.seen) return true;
  return remembered.open;
}

export function readRemembered(key: string): Remembered | undefined {
  let stored: string | null;
  try {
    stored = localStorage.getItem(key);
  } catch {
    return undefined;
  }
  if (stored === null) return undefined;
  try {
    const parsed: unknown = JSON.parse(stored);
    if (typeof parsed !== "object" || parsed === null) return undefined;
    const { open, seen } = parsed as Record<string, unknown>;
    return typeof open === "boolean" && typeof seen === "string" ? { open, seen } : undefined;
  } catch {
    return undefined;
  }
}

export function remember(key: string, value: Remembered): void {
  try {
    localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Storage blocked: the choice lasts for this page only.
  }
}

export interface OpenCards {
  /** Whether the card named `name` shows open, given what needs the Owner on it now. */
  isOpen(name: string, needs: string, openByDefault?: boolean): boolean;
  /** The Owner opened or closed it (or all of them): remembered with what needed them then. */
  setOpen(name: string, open: boolean, needs: string): void;
}

/** The open or closed cards of one kind on a page, remembered in this browser. */
export function useOpenCards(kind: CardKind): OpenCards {
  // What the Owner chose on this page, ahead of what the browser remembered from before.
  const [chosen, setChosen] = useState<Readonly<Record<string, Remembered>>>({});
  const isOpen = useCallback(
    (name: string, needs: string, openByDefault = false) => shownOpen(chosen[name] ?? readRemembered(openKey(kind, name)), needs, openByDefault),
    [chosen, kind],
  );
  const setOpen = useCallback(
    (name: string, open: boolean, needs: string) => {
      const value = { open, seen: needs };
      remember(openKey(kind, name), value);
      setChosen((current) => ({ ...current, [name]: value }));
    },
    [kind],
  );
  return { isOpen, setOpen };
}
