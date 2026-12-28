import { expect, test } from "@playwright/test";
import { ask, creds, signIn } from "./helpers";

test("wrong password shows a generic error, right password signs in", async ({ page }) => {
  const c = creds("admin");
  await page.goto("/finance");
  await expect(page).toHaveURL(/\/login\?next=/);
  await page.getByLabel("Email").fill(c.email);
  await page.getByLabel("Password").fill("not-the-password");
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toBeVisible();
  await page.getByLabel("Password").fill(c.password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).toHaveURL(/\/finance$/);
  await expect(page.getByTestId("finance-summary")).toBeVisible();
});

test("employee: no department tabs in the menu and their pages are refused", async ({ page }) => {
  await signIn(page, "employee");
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link", { name: "Assistant" })).toBeVisible();
  for (const name of ["HR", "IT", "Finance", "Documents", "Communications"]) {
    await expect(nav.getByRole("link", { name })).toHaveCount(0);
  }
  for (const p of ["/finance", "/documents", "/it", "/communications"]) {
    await page.goto(p);
    await expect(page.getByTestId("forbidden")).toBeVisible();
  }
});

test("HR sees only the HR tab; an IT ticket from the Assistant goes to the administrator", async ({ page }) => {
  await signIn(page, "hr");
  const nav = page.getByRole("navigation", { name: "Main" });
  await expect(nav.getByRole("link", { name: "HR" })).toBeVisible();
  for (const name of ["IT", "Finance", "Documents", "Communications"]) {
    await expect(nav.getByRole("link", { name })).toHaveCount(0);
  }
  await ask(page, "My laptop is not working, generate an IT ticket");
  await expect(page.getByTestId("approval-sent-to-admin").last()).toBeVisible({ timeout: 30_000 });
});

test("sign out returns to the sign-in page", async ({ page }) => {
  await signIn(page, "admin");
  await page.getByTestId("user-menu").click();
  await page.getByRole("menuitem", { name: "Sign out" }).click();
  await expect(page).toHaveURL(/\/login/);
});

test("sign up: the request waits for an administrator, who approves it with a role", async ({ browser }) => {
  const email = `e2e.signup.${Date.now()}@example.com`;
  const pw = "E2e-Signup-Passw0rd-long";
  const page = await browser.newPage();
  await page.goto("/login");
  await page.getByRole("link", { name: "Create an account" }).click();
  await expect(page).toHaveURL(/\/signup$/);
  await page.getByLabel("Full name").fill("Signup Tester");
  await page.getByLabel("Work email").fill(email);
  await page.getByRole("textbox", { name: /^Password/ }).fill(pw);
  await page.getByLabel("Confirm password").fill(pw);
  await page.getByLabel("Access you need").selectOption("it");
  await page.getByRole("button", { name: "Create account" }).click();
  await expect(page.getByTestId("signup-done")).toContainText("administrator");
  await page.goto("/login");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(pw);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("alert")).toContainText("waiting for an administrator");

  const admin = await browser.newPage();
  await signIn(admin, "admin");
  await admin.goto("/admin");
  const row = admin.getByRole("row").filter({ hasText: email });
  await expect(row).toContainText("Waiting for approval");
  await row.getByRole("button", { name: "Approve" }).click();
  const dlg = admin.getByRole("dialog");
  await expect(dlg.getByRole("checkbox", { name: "It" })).toBeChecked();
  await dlg.getByRole("button", { name: "Approve" }).click();
  await expect(row).toContainText("Active");

  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page).not.toHaveURL(/\/login/);
});
