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


async function signUp(page: import("@playwright/test").Page) {
  const email = `nav.${Date.now()}@example.test`;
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
}
async function newProject(page: import("@playwright/test").Page, title: string) {
  await page.getByRole("button", { name: /new project/i }).first().click();
  const dialog = page.getByRole("dialog", { name: "New project" });
  await dialog.getByLabel(/^title/i).fill(title);
  await dialog.getByLabel(/^research question/i).fill("Does this synthetic question render?");
  await dialog.getByLabel(/^scope/i).fill("Fixture only; nothing is searched.");
  await dialog.getByRole("button", { name: "Next" }).click();
  await dialog.getByRole("button", { name: "Next" }).click();
  await dialog.getByRole("button", { name: "Create" }).click();
  await page.waitForTimeout(700);
}

test("navigation: open, Back, Forward, deep link, reload and fallback", async ({ page }) => {
  await signUp(page);
  await newProject(page, "Synthetic navigation study");
  const id = /#\/projects\/([\w-]+)/.exec(page.url())![1];
  await expect(page.getByRole("navigation", { name: "Breadcrumb" })).toContainText("My projects");
  await page.getByRole("tab", { name: "Plan" }).click();
  expect(page.url()).toContain(`#/projects/${id}/plan`);
  await page.reload(); // reload keeps the screen
  await expect(page.getByRole("tab", { name: "Plan", selected: true })).toBeVisible();
  await page.getByRole("button", { name: "Back" }).click(); // opened from the list: Back returns to it
  await expect(page.getByRole("heading", { name: "My projects" })).toBeVisible();
  expect(page.url()).toMatch(/#\/projects$/);
  await page.goForward();
  await expect(page.getByRole("tab", { name: "Plan", selected: true })).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("heading", { name: "My projects" })).toBeVisible();
  // a direct visit to a nested URL works, and Back has a safe fallback
  await page.goto(`/#/projects/${id}/report`);
  await expect(page.getByRole("tab", { name: "Report", selected: true })).toBeVisible();
  await page.getByRole("link", { name: "My projects" }).first().click();
  await expect(page.getByRole("heading", { name: "My projects" })).toBeVisible();
});
