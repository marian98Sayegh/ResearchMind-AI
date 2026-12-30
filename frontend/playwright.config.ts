import { defineConfig } from "@playwright/test";
import path from "node:path";
import { fileURLToPath } from "node:url";

/** End-to-end tests run a REAL accounts API (role=accounts, local test mailbox, fixture-only: no research is started) on a throw-away database
 *  (researchmind_v21_e2e, recreated per run by scripts/e2e_prepare.py) and the dashboard dev server, on ports that never clash with the dev setup. */
const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const py = process.env.E2E_PYTHON ?? (process.platform === "win32" ? path.join(root, ".venv", "Scripts", "python.exe") : path.join(root, ".venv", "bin", "python"));
const API = 8777, APP = 5180;
const q = (s: string) => `"${s}"`;

export default defineConfig({
  testDir: "./e2e",
  timeout: 60_000,
  workers: 1,
  fullyParallel: false,
  retries: process.env.CI ? 1 : 0,
  reporter: process.env.CI ? [["list"], ["html", { open: "never" }]] : "list",
  use: { baseURL: `http://localhost:${APP}`, channel: process.env.PW_CHANNEL || undefined, trace: "retain-on-failure", screenshot: "only-on-failure" },
  webServer: [
    {
      command: `${q(py)} scripts/e2e_prepare.py && ${q(py)} scripts/serve_api.py --role accounts --port ${API}`,
      cwd: root,
      url: `http://127.0.0.1:${API}/healthz`,
      timeout: 120_000,
      reuseExistingServer: false,
      env: {
        RM_DB_NAME: "researchmind_v21_e2e", RM_MAILBOX_DIR: path.join(root, ".e2e", "mailbox"), RM_MAIL_MODE: "local_test",
        RM_PUBLIC_APP_URL: `http://localhost:${APP}`, RM_API_CORS_ORIGINS: `http://localhost:${APP}`,
      },
    },
    {
      command: `npx vite --host localhost --port ${APP}`,
      url: `http://localhost:${APP}`,
      timeout: 60_000,
      reuseExistingServer: false,
      env: { VITE_API_URL: `http://localhost:${API}` },
    },
  ],
});
