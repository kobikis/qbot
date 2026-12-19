import { SegmentedControl } from "@/components/ui/segmented-control";
import { THEME_PREFERENCES, useThemePreference } from "@/lib/theme";
import type { SettingsSection } from "../sections";

function Appearance() {
  const [preference, setPreference] = useThemePreference();
  return (
    <div className="flex flex-col gap-2">
      <p id="theme-label" className="m-0 text-sm text-muted-foreground">
        Theme: System follows this Mac. Remembered in this browser.
      </p>
      <SegmentedControl labelledBy="theme-label" choices={THEME_PREFERENCES} value={preference} onChange={setPreference} />
    </div>
  );
}

export const section: SettingsSection = { id: "appearance", title: "Appearance", order: 90, Component: Appearance };
