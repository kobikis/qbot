import { describe, expect, it } from "vitest";
import { splitFigures, textDirection } from "./text-direction";

describe("textDirection", () => {
  it("reads Hebrew right to left, even when it opens with English", () => {
    expect(textDirection("מתי הרכבת הבאה לנתניה?")).toBe("rtl");
    expect(textDirection("Moovit החזיר לי שגיאה 403.")).toBe("rtl");
    expect(textDirection("RDL 2×8, RPE 7: תרגיל לירך האחורית")).toBe("rtl");
  });

  it("leaves English alone, also with a Hebrew word in it", () => {
    expect(textDirection("What does the word שלום mean in English?")).toBeUndefined();
    expect(textDirection("3×5–6")).toBeUndefined();
    expect(textDirection("")).toBeUndefined();
  });

  it("goes by the words, not by code or a link's address", () => {
    expect(textDirection("[הסרטון](https://www.youtube.com/watch?v=a-very-long-address-in-latin-letters)")).toBe("rtl");
    expect(textDirection("הריצו:\n```\nuv run something with many latin letters\n```")).toBe("rtl");
  });
});

describe("splitFigures", () => {
  it("cuts out the runs of figures a right-to-left line would turn around", () => {
    expect(splitFigures("סקוואט 3×5–6 ואז 7–8")).toEqual([
      { text: "סקוואט ", figures: false },
      { text: "3×5–6", figures: true },
      { text: " ואז ", figures: false },
      { text: "7–8", figures: true },
    ]);
    // The comma after it belongs to the sentence.
    expect(splitFigures("10:00–12:30, ואז")).toEqual([
      { text: "10:00–12:30", figures: true },
      { text: ", ואז", figures: false },
    ]);
    expect(splitFigures("יום 3 בשבוע")).toEqual([{ text: "יום 3 בשבוע", figures: false }]);
  });
});
