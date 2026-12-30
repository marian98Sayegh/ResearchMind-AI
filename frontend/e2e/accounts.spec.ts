import { expect, test } from "@playwright/test";
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const MAILBOX = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..", "..", ".e2e", "mailbox");
const PASSWORD = "correct horse battery staple 42";

/** The local test mailbox holds the messages the API wrote instead of sending (nothing is emailed). */
function linkFor(address: string): string {
  const deadline = Date.now() + 15_000;
  while (Date.now() < deadline) {
    for (const f of fs.existsSync(MAILBOX) ? fs.readdirSync(MAILBOX) : []) {
      const msg = JSON.parse(fs.readFileSync(path.join(MAILBOX, f), "utf8"));
      const m = msg.to === address && /http:\/\/localhost:\d+\/#\/verify-email\?token=[\w-]+/.exec(msg.text);
      if (m) return m[0];
    }
  }
  throw new Error("no verification message in the local mailbox");
}

test("register, verify by mailbox link, log in, create a project, log out", async ({ page, context }) => {
  const email = `e2e.${Date.now()}@example.test`;

  // register: the page must say the message went to a local mailbox, never that it was emailed
  await page.goto("/#/register");
  await page.locator("input[name=email]").fill(email);
  await page.locator("form:has(input[name=email]) input[type=password]").fill(PASSWORD);
  await page.locator("form").getByRole("button", { name: /create account/i }).click();
  await expect(page.getByRole("region", { name: "Check your email" })).toContainText(/local mailbox instead of being emailed/);

  // an unverified account cannot sign in
  await page.goto("/#/login");
  await page.locator("input[name=email]").fill(email);
  await page.locator("form:has(input[name=email]) input[type=password]").fill(PASSWORD);
  await page.locator("form").getByRole("button", { name: /^sign in$/i }).click();
  await expect(page.getByText(/not active yet/i)).toBeVisible();

  // verify through the mailbox link; the one-time token is scrubbed from the address bar
  await page.goto(linkFor(email));
  await expect(page.getByText(/your email address is verified/i)).toBeVisible();
  expect(page.url()).not.toContain("token=");

  // log in: personalised dashboard, HttpOnly + SameSite=Strict cookie, nothing secret in page storage
  await page.goto("/#/login");
  await page.locator("input[name=email]").fill(email);
  await page.locator("form:has(input[name=email]) input[type=password]").fill(PASSWORD);
  await page.locator("form").getByRole("button", { name: /^sign in$/i }).click();
  await expect(page.getByRole("heading", { name: "My projects" })).toBeVisible();
  await expect(page.getByText(/no projects yet/i).first()).toBeVisible();
  const cookie = (await context.cookies()).find((c) => c.name === "rm_session");
  expect(cookie).toMatchObject({ httpOnly: true, sameSite: "Strict", path: "/" });
  expect(await page.evaluate(() => document.cookie)).toBe("");
  expect(await page.evaluate(() => JSON.stringify([localStorage, sessionStorage]).includes("correct horse"))).toBe(false);

  // create a project (creating never starts research)
  await page.getByRole("button", { name: /new project/i }).first().click();
  const dialog = page.getByRole("dialog", { name: "New project" });
  await dialog.getByLabel(/^title/i).fill("E2E fixture project");
  await dialog.getByLabel(/^research question/i).fill("Does the end-to-end test create a project?");
  await dialog.getByLabel(/^scope/i).fill("Fixture only; nothing is searched.");
  await dialog.getByRole("button", { name: "Next" }).click();
  await dialog.getByRole("button", { name: "Next" }).click();
  await dialog.getByRole("button", { name: "Create" }).click();
  await expect(page.getByText("E2E fixture project").first()).toBeVisible();

  // the session survives a reload
  await page.reload();
  await expect(page.getByText(email.split("@")[0]).first()).toBeVisible();

  // log out: the server-side session is revoked, the dashboard returns to the sign-in page
  await page.getByRole("button", { name: /sign out/i }).click();
  await expect(page.locator("input[name=email]")).toBeVisible();
  const still = await page.evaluate(() => fetch("http://localhost:8777/v1/auth/session", { credentials: "include" }).then((r) => r.json()));
  expect(still.authenticated).toBe(false);
});

test("a second account cannot see the first account's project", async ({ page }) => {
  const mk = async (email: string) => {
    await page.goto("/#/register");
    await page.locator("input[name=email]").fill(email);
    await page.locator("form:has(input[name=email]) input[type=password]").fill(PASSWORD);
    await page.locator("form").getByRole("button", { name: /create account/i }).click();
    await expect(page.getByRole("region", { name: "Check your email" })).toBeVisible();
    await page.goto(linkFor(email));
    await expect(page.getByText(/your email address is verified/i)).toBeVisible();
    await page.goto("/#/login");
    await page.locator("input[name=email]").fill(email);
    await page.locator("form:has(input[name=email]) input[type=password]").fill(PASSWORD);
    await page.locator("form").getByRole("button", { name: /^sign in$/i }).click();
    await expect(page.getByRole("heading", { name: "My projects" })).toBeVisible();
  };
  await mk(`e2e.other.${Date.now()}@example.test`);
  await expect(page.getByText("E2E fixture project")).toHaveCount(0);
  await expect(page.getByText(/no projects yet/i).first()).toBeVisible();
});
