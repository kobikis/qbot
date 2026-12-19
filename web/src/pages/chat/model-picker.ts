/** The Chat page's model picker, next to Ask: Auto (qbot picks per request) or one of Claude's
 * models. Each Conversation remembers the Owner's last choice (qbot.conversations.routes). */

/** What the picker needs of Settings → Model (qbot.model.routes.ModelView). */
export interface PickerSource {
  readonly provider: "anthropic" | "ollama";
  readonly claudeModels: readonly { readonly id: string; readonly label: string }[];
}

export interface PickerChoice {
  readonly value: string;
  readonly label: string;
}

export const AUTO = "auto";

/** Auto, then each Claude model by label; none on Ollama, where the picker is hidden. */
export function pickerChoices(source: PickerSource | undefined): readonly PickerChoice[] {
  if (source === undefined || source.provider === "ollama") return [];
  return [{ value: AUTO, label: "Auto" }, ...source.claudeModels.map((model) => ({ value: model.id, label: model.label }))];
}

/** The API path of a Conversation's remembered choice. */
export function conversationPath(open: string): string {
  return `/api/conversations/${encodeURIComponent(open)}`;
}
