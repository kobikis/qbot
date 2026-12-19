import { expect, test } from "vitest";
import { messageFilesRefusal } from "./message-files";

const file = (name: string, type: string, size: number) => new File([new Uint8Array(size)], name, { type });

test("a message takes up to 10 images, audio or video files, 25 MB together", () => {
  expect(messageFilesRefusal([file("a.png", "image/png", 10), file("b.ogg", "audio/ogg", 10)])).toBeUndefined();
  expect(messageFilesRefusal(Array.from({ length: 11 }, () => file("a.png", "image/png", 1)))).toBe("A message can carry at most 10 files.");
  expect(messageFilesRefusal([file("a.mp4", "video/mp4", 13 * 1024 * 1024), file("b.mp4", "video/mp4", 13 * 1024 * 1024)])).toBe(
    "The files on one message can be at most 25 MB together.",
  );
  expect(messageFilesRefusal([file("a.pdf", "application/pdf", 1)])).toMatch(/^a\.pdf is an unsupported type/);
  expect(messageFilesRefusal([file("scan.png", "image/png", 6 * 1024 * 1024)])).toBe("scan.png is too large for qbot to see: an image on a message can be at most 5 MB.");
});
