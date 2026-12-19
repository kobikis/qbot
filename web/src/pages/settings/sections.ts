import type { ComponentType } from "react";

/**
 * A Settings section: a file in ./sections/ that exports `section`. Settings finds them itself,
 * so a ticket adds its section (Model, Connections…) as a new file, without editing a shared list.
 */
export interface SettingsSection {
  /** Its path under /settings, e.g. "secrets". */
  readonly id: string;
  readonly title: string;
  /** Where it sits in the list: lower first. */
  readonly order: number;
  readonly Component: ComponentType;
}

const modules = import.meta.glob<{ section: SettingsSection }>(["./sections/*.tsx", "!./sections/*.test.tsx"], { eager: true });

export const SETTINGS_SECTIONS: readonly SettingsSection[] = Object.values(modules)
  .map((module) => module.section)
  .sort((a, b) => a.order - b.order || a.title.localeCompare(b.title));
