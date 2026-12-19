import { useSyncExternalStore } from "react";

/**
 * The Owner's theme choice. "system" follows `prefers-color-scheme`; "dark" and "light" override
 * it. The override is stored in this browser and shown as `<html data-theme>`, which index.css
 * reads. index.html applies it before the first paint.
 */
export type ThemePreference = "system" | "dark" | "light";

export const THEME_STORAGE_KEY = "qbot-theme";

export const THEME_PREFERENCES: readonly { readonly value: ThemePreference; readonly label: string }[] = [
  { value: "system", label: "System" },
  { value: "dark", label: "Dark" },
  { value: "light", label: "Light" },
];

const CHANGED = "qbot-theme-changed";

function readPreference(): ThemePreference {
  const theme = document.documentElement.dataset.theme;
  return theme === "dark" || theme === "light" ? theme : "system";
}

export function applyThemePreference(preference: ThemePreference): void {
  const root = document.documentElement;
  try {
    if (preference === "system") localStorage.removeItem(THEME_STORAGE_KEY);
    else localStorage.setItem(THEME_STORAGE_KEY, preference);
  } catch {
    // Storage blocked: the choice lasts for this page only.
  }
  if (preference === "system") delete root.dataset.theme;
  else root.dataset.theme = preference;
  window.dispatchEvent(new Event(CHANGED));
}

function subscribe(onChange: () => void): () => void {
  // Another tab's choice arrives as a storage event.
  const fromOtherTab = (event: StorageEvent) => {
    if (event.key !== THEME_STORAGE_KEY) return;
    const value = event.newValue;
    const root = document.documentElement;
    if (value === "dark" || value === "light") root.dataset.theme = value;
    else delete root.dataset.theme;
    onChange();
  };
  window.addEventListener(CHANGED, onChange);
  window.addEventListener("storage", fromOtherTab);
  return () => {
    window.removeEventListener(CHANGED, onChange);
    window.removeEventListener("storage", fromOtherTab);
  };
}

/** The Owner's theme choice and a setter that stores it. */
export function useThemePreference(): [ThemePreference, (preference: ThemePreference) => void] {
  const preference = useSyncExternalStore(subscribe, readPreference);
  return [preference, applyThemePreference];
}
