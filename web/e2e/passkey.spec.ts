import { mkdirSync } from "node:fs";
import { dirname } from "node:path";
import { expect, request, test, type Page } from "@playwright/test";
import { OWNER_STATE } from "../playwright.config";

/**
 * The Owner's whole login, with Chromium's virtual authenticator standing in for Touch ID. It runs
 * first, on an empty data dir, and saves the signed-in session for every other spec.
 */
test("the Owner registers a passkey, signs out and in, and uses the recovery code", async ({ page, context, baseURL }) => {
  const cdp = await context.newCDPSession(page);
  await cdp.send("WebAuthn.enable");
  await cdp.send("WebAuthn.addVirtualAuthenticator", {
    options: {
      protocol: "ctap2",
      transport: "internal",
      hasResidentKey: true,
      hasUserVerification: true,
      isUserVerified: true,
      automaticPresenceSimulation: true,
    },
  });

  // First visit: register a passkey, and see the recovery code once.
  await page.goto("/");
  await expect(page.getByRole("heading", { name: "Welcome to qbot" })).toBeVisible();
  await page.getByRole("button", { name: "Register a passkey" }).click();
  await expect(page.getByRole("heading", { name: "Save your recovery code" })).toBeVisible();
  const code = await page.getByLabel("Recovery code", { exact: true }).innerText();
  expect(code).toMatch(/^[0-9A-Z]{5}(-[0-9A-Z]{5}){3}$/);
  await page.getByRole("button", { name: "I've saved it" }).click();
  await expectSignedIn(page);

  // Without a session, the API answers 401; the login doesn't.
  const stranger = await request.newContext({ baseURL });
  expect((await stranger.get("/api/secrets")).status()).toBe(401);
  expect((await stranger.get("/api/auth/state")).status()).toBe(200);
  await stranger.dispose();

  // Sign out, then back in with the passkey.
  await signOut(page);
  await page.getByRole("button", { name: "Sign in with a passkey" }).click();
  await expectSignedIn(page);

  // Sign out, then use the recovery code: a wrong one first.
  await signOut(page);
  await page.getByRole("button", { name: "Use your recovery code" }).click();
  await page.getByLabel("Recovery code", { exact: true }).fill("AAAAA-BBBBB-CCCCC-DDDDD");
  await page.getByRole("button", { name: "Sign in", exact: true }).click();
  await expect(page.getByRole("alert")).toHaveText("That recovery code doesn't work.");
  await page.getByLabel("Recovery code", { exact: true }).fill(code.toLowerCase());
  await page.getByRole("button", { name: "Sign in", exact: true }).click();

  // The code is spent: a new one shows once, then a new passkey.
  await expect(page.getByRole("heading", { name: "Save your new recovery code" })).toBeVisible();
  const newCode = await page.getByLabel("Recovery code", { exact: true }).innerText();
  expect(newCode).not.toBe(code);
  await page.getByRole("button", { name: "I've saved it" }).click();
  await expect(page.getByRole("heading", { name: "Register a new passkey" })).toBeVisible();
  await page.getByRole("button", { name: "Register a passkey" }).click();
  await expectSignedIn(page);

  // The new passkey signs in.
  await signOut(page);
  await page.getByRole("button", { name: "Sign in with a passkey" }).click();
  await expectSignedIn(page);

  mkdirSync(dirname(OWNER_STATE), { recursive: true });
  await context.storageState({ path: OWNER_STATE });
});

async function expectSignedIn(page: Page) {
  await expect(page.getByRole("navigation", { name: "Main" })).toBeVisible();
  await expect(page.getByRole("heading", { level: 1, name: "Chat" })).toBeVisible();
}

async function signOut(page: Page) {
  await page.getByRole("button", { name: "Sign out" }).click();
  await expect(page.getByRole("heading", { name: "Sign in" })).toBeVisible();
}
