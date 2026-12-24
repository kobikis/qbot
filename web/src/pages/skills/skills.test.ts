import { afterEach, describe, expect, it, vi } from "vitest";
import { firstLine, MAX_ZIP_BYTES, readUpload, reviewZip, shortVersion, sizeText, skillNeeds, skillsSummary, type Skill } from "./skills";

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

describe("a collapsed Skill", () => {
  it("shows the first line of its description", () => {
    expect(firstLine("Plans a weekend trip.")).toBe("Plans a weekend trip.");
    expect(firstLine("\n  Plans a trip.  \nThen books it.")).toBe("Plans a trip.");
    expect(firstLine("")).toBe("");
  });

  it("needs the Owner only when qbot leaves it out", () => {
    expect(skillNeeds(skill("a", true))).toBe("");
    expect(skillNeeds({ ...skill("a", true), problem: "Its files changed on disk." })).not.toBe("");
  });
});

describe("a zipped Skill", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("goes to qbot as base64, and comes back as the files Add sends", async () => {
    const checked = { files: [{ path: "SKILL.md", text: "x" }], review: { name: "a", description: "d", version: "v", files: [], skipped: [], scripts: [] } };
    const fetched = vi.fn(() => Promise.resolve(new Response(JSON.stringify(checked))));
    vi.stubGlobal("fetch", fetched);

    expect(await reviewZip(new File(["PK"], "a.zip"))).toEqual(checked);
    expect(fetched).toHaveBeenCalledWith("/api/skills/review-zip", expect.objectContaining({ method: "POST", body: JSON.stringify({ data: "UEs=" }) }));
  });

  it("is refused unread when it's too large", async () => {
    const fetched = vi.fn();
    vi.stubGlobal("fetch", fetched);

    await expect(reviewZip(new File([new Uint8Array(MAX_ZIP_BYTES + 1)], "a.zip"))).rejects.toThrow("The zip is too large: a Skill may be at most 1 MB.");
    expect(fetched).not.toHaveBeenCalled();
  });
});
