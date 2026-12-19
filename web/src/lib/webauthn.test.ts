import { expect, test } from "vitest";
import { fromBase64url, toBase64url } from "./webauthn";

test("base64url round-trips bytes without padding", () => {
  const bytes = new Uint8Array([0, 251, 255, 62, 63, 1]);

  const text = toBase64url(bytes.buffer);

  expect(text).toBe("APv_Pj8B");
  expect([...fromBase64url(text)]).toEqual([...bytes]);
});
