/**
 * Which way a text reads. The browser's own `dir="auto"` goes by the first letter, so a Hebrew
 * answer that opens with "Moovit" or "RPE" would sit on the left: this goes by the letters of the
 * whole text instead. Slack has the same rules (qbot.slack.direction).
 */

const RTL_LETTERS = /[\p{Script=Hebrew}\p{Script=Arabic}]/gu;
const LTR_LETTERS = /[\p{Script=Latin}\p{Script=Cyrillic}\p{Script=Greek}]/gu;
/** Code, a link's address and a bare address say nothing about the language around them. */
const NOT_PROSE = /```[\s\S]*?(?:```|$)|`[^`\n]*`|\]\([^)\s]*\)|\b(?:https?:\/\/|www\.)\S+/g;
/** Hebrew prose is full of English names and terms, so it needn't be most of the letters. */
const RTL_SHARE = 0.3;

/** "rtl" for text that is mainly Hebrew (or Arabic), else undefined: the page's own direction. */
export function textDirection(text: string): "rtl" | undefined {
  const prose = text.replace(NOT_PROSE, " ");
  const rtl = prose.match(RTL_LETTERS)?.length ?? 0;
  if (rtl === 0) return undefined;
  const ltr = prose.match(LTR_LETTERS)?.length ?? 0;
  return rtl / (rtl + ltr) >= RTL_SHARE ? "rtl" : undefined;
}

/** Numbers joined by a sign: `3×5–6`, `7–8`, `10:00–12:00`, `50 / 60`. */
const FIGURES = /\d+(?:[.,:]\d+)*%?(?:\s?[×x*–—−/+=-]\s?\d+(?:[.,:]\d+)*%?)+/g;

/**
 * The text cut where a run of figures starts and ends. In right-to-left text the browser turns
 * such a run around (`3×5–6` shows as `6–5×3`), so each one is drawn left to right on its own.
 */
export function splitFigures(text: string): { readonly text: string; readonly figures: boolean }[] {
  const parts: { text: string; figures: boolean }[] = [];
  let from = 0;
  for (const match of text.matchAll(FIGURES)) {
    if (match.index > from) parts.push({ text: text.slice(from, match.index), figures: false });
    parts.push({ text: match[0], figures: true });
    from = match.index + match[0].length;
  }
  if (from < text.length) parts.push({ text: text.slice(from), figures: false });
  return parts;
}
