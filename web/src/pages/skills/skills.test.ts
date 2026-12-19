import { describe, expect, it } from "vitest";
import { readUpload, shortVersion, sizeText, skillsSummary, type Skill } from "./skills";

function skill(name: string, enabled: boolean): Skill {
  return { name, description: "d", version: "a".repeat(64), enabled, origin: "upload", addedAt: "2026-12-19T09:00:00+00:00", files: [], problem: null };
}

describe("the Skills page's words", () => {
  it("sums the library up", () => {
    expect(skillsSummary([])).toBe("No Skills yet");
    expect(skillsSummary([skill("a", true)])).toBe("1 Skill, enabled");
    expect(skillsSummary([skill("a", false)])).toBe("1 Skill, disabled");
    expect(skillsSummary([skill("a", true), skill("b", false), skill("c", true)])).toBe("3 Skills, 2 enabled");
  });

  it("shows a version short, and sizes in plain units", () => {
    expect(shortVersion("1a2b3c4d5e")).toBe("1a2b3c4");
    expect(sizeText(812)).toBe("812 B");
    expect(sizeText(2048)).toBe("2.0 KB");
    expect(sizeText(3 * 1024 * 1024)).toBe("3.0 MB");
  });
});

describe("an upload", () => {
  it("keeps each file's path in its folder, or its name", async () => {
    const lone = new File(["---\nname: a\n---"], "SKILL.md");
    const inFolder = new File(["# Lisbon"], "lisbon.md");
    Object.defineProperty(inFolder, "webkitRelativePath", { value: "trip/references/lisbon.md" });

    expect(await readUpload([lone, inFolder])).toEqual([
      { path: "SKILL.md", text: "---\nname: a\n---" },
      { path: "trip/references/lisbon.md", text: "# Lisbon" },
    ]);
  });
});
