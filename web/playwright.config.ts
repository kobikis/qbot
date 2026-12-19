import { fileURLToPath } from "node:url";
import { defineConfig, devices } from "@playwright/test";

// Each worktree runs its own server: QBOT_E2E_PORT keeps them apart. The server is always
// started fresh (never reused), so a test can't talk to another checkout's app.
const PORT = Number(process.env.QBOT_E2E_PORT ?? 3199);
const REPO_ROOT = fileURLToPath(new URL("..", import.meta.url));
const WEB_DIST = fileURLToPath(new URL("./dist", import.meta.url));

export default defineConfig({
  testDir: "e2e",
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: 0,
  reporter: "list",
  use: {
    baseURL: `http://127.0.0.1:${PORT}`,
    trace: "retain-on-failure",
  },
  projects: [{ name: "chromium", use: { ...devices["Desktop Chrome"] } }],
  // The app as it runs for real: FastAPI serving the built UI (`make web` builds it first).
  webServer: {
    command: `uv run --locked uvicorn qbot.app:create_app --factory --host 127.0.0.1 --port ${PORT}`,
    cwd: REPO_ROOT,
    env: { QBOT_WEB_DIST: WEB_DIST },
    url: `http://127.0.0.1:${PORT}/api/health`,
    reuseExistingServer: false,
    timeout: 60_000,
  },
});
