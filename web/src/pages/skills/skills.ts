/** The Skill library as the API sends it (qbot.skills.library). */

export interface SkillFileInfo {
  readonly path: string;
  readonly size: number;
}

export interface Skill {
  readonly name: string;
  readonly description: string;
  /** The content hash it is fixed at. */
  readonly version: string;
  readonly enabled: boolean;
  /** An upload on this page, or a proposed Skill the Owner approved (Save as skill). */
  readonly origin: "upload" | "proposal";
  readonly addedAt: string;
  readonly files: readonly SkillFileInfo[];
  /** Why qbot leaves it out (its files changed on disk), or null. */
  readonly problem: string | null;
}

export interface SkillsView {
  readonly skills: readonly Skill[];
  /** How many are enabled, when more than the page warns about. */
  readonly crowded: number | null;
}

/** A Skill as it would be added: what the review shows before Add. */
export interface Review {
  readonly name: string;
  readonly description: string;
  readonly version: string;
  readonly files: readonly SkillFileInfo[];
  readonly skipped: readonly string[];
}

export interface UploadFile {
  readonly path: string;
  readonly text: string;
}

/** A version as the Owner reads it: the content hash cut to 7 characters. */
export function shortVersion(version: string): string {
  return version.slice(0, 7);
}

export function sizeText(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

/** What a collapsed Skill shows of its description: the first line with words on it. */
export function firstLine(text: string): string {
  return text.split("\n").find((line) => line.trim() !== "")?.trim() ?? "";
}

/** What on a Skill needs the Owner (qbot leaves it out), for its remembered open state; "" for nothing. */
export function skillNeeds(skill: Skill): string {
  return skill.problem ?? "";
}

/** "2 Skills, 1 enabled", "1 Skill, enabled", "No Skills yet". */
export function skillsSummary(skills: readonly Skill[]): string {
  if (skills.length === 0) return "No Skills yet";
  const enabled = skills.filter((skill) => skill.enabled).length;
  if (skills.length === 1) return `1 Skill, ${enabled === 1 ? "enabled" : "disabled"}`;
  return `${skills.length} Skills, ${enabled} enabled`;
}

export function originText(skill: Skill): string {
  return skill.origin === "proposal" ? "Saved from an answer" : "Uploaded";
}

/** Picked files as the API takes them: each one's path in the folder (or its name) and its text. */
export async function readUpload(files: Iterable<File>): Promise<UploadFile[]> {
  const read: UploadFile[] = [];
  for (const file of files) {
    read.push({ path: file.webkitRelativePath || file.name, text: await file.text() });
  }
  return read;
}
