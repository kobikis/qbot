import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { defineConfig, devices } from "@playwright/test";

// Each worktree runs its own server: QBOT_E2E_PORT keeps them apart. The server is always
// started fresh (never reused), so a test can't talk to another checkout's app.
const PORT = Number(process.env.QBOT_E2E_PORT ?? 3199);
const REPO_ROOT = fileURLToPath(new URL("..", import.meta.url));
const WEB_DIST = fileURLToPath(new URL("./dist", import.meta.url));
// The e2e app empties this on start, so every run begins with no Owner.
const DATA_DIR = join(tmpdir(), `qbot-e2e-${PORT}`);
/** The signed-in Owner's cookies, saved by passkey.spec.ts for every other spec. */
export const OWNER_STATE = fileURLToPath(new URL("./e2e/.auth/owner.json", import.meta.url));

export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: "list",
  use: {
    // localhost, not 127.0.0.1: passkeys need a domain name.
    baseURL: `http://localhost:${PORT}`,
    trace: "retain-on-failure",
  },
  projects: [
    // First, the Owner registers a passkey (and goes through the whole login), from an empty data dir.
    { name: "owner", testMatch: /passkey\.spec\.ts/, use: { ...devices["Desktop Chrome"] } },
    // Every other spec runs signed in as that Owner.
    {
      name: "chromium",
      testIgnore: [/passkey\.spec\.ts/, /\.after\.spec\.ts/],
      dependencies: ["owner"],
      use: { ...devices["Desktop Chrome"], storageState: OWNER_STATE },
    },
    // Last, alone: specs that disturb the whole app (qbot's agent going down) as `*.after.spec.ts`.
    {
      name: "after",
      testMatch: /\.after\.spec\.ts/,
      dependencies: ["chromium"],
      use: { ...devices["Desktop Chrome"], storageState: OWNER_STATE },
    },
  ],
  // The app as it runs for real, serving the built UI (`make web` builds it first), with the fakes
  // in tests/e2e_app.py: an empty data dir and secrets in memory.
  webServer: {
    command: `uv run --locked uvicorn e2e_app:create_e2e_app --factory --app-dir tests --host 127.0.0.1 --port ${PORT}`,
    cwd: REPO_ROOT,
    env: { QBOT_WEB_DIST: WEB_DIST, QBOT_DATA_DIR: DATA_DIR, QBOT_PORT: String(PORT) },
    url: `http://127.0.0.1:${PORT}/api/health`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
