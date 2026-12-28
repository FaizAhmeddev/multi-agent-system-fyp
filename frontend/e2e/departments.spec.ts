import { expect, test } from "@playwright/test";
import { signIn } from "./helpers";

test("IT: IT staff raise a complaint and get the ticket number and confirmation page", async ({ page, context }) => {
  await signIn(page, "it");
  await page.goto("/it");
  await page.getByRole("button", { name: "New complaint" }).click();
  const dlg = page.getByRole("dialog");
  await dlg.getByLabel("Department").selectOption("Sales");
  await dlg.getByLabel("What is wrong?").fill("My laptop cannot join the office Wi-Fi since this morning (e2e).");
  await page.getByRole("button", { name: "Submit complaint" }).click();
  const done = page.getByTestId("ticket-created");
  await expect(done).toContainText(/ITK-\d{6}/);
  const [popup] = await Promise.all([context.waitForEvent("page"), done.getByRole("link", { name: /confirmation/ }).click()]);
  await expect(popup.getByText("Complaint submitted")).toBeVisible();
});

test("Finance: add a person, then delete only after typing the full name", async ({ page }) => {
  await signIn(page, "finance");
  await page.goto("/finance");
  await page.getByRole("button", { name: "Add person" }).click();
  const dlg = page.getByRole("dialog");
  const name = `E2e Person ${Date.now() % 100000}`;
  await dlg.getByLabel("Full name").fill(name);
  await dlg.getByLabel("Email").fill(`e2e.${Date.now()}@example.com`);
  await dlg.getByLabel("Department").selectOption("Sales");
  await dlg.getByLabel("Job title").fill("Account Manager");
  await dlg.getByLabel("Monthly salary").fill("150000");
  await dlg.getByLabel("Start date").fill("2026-12-01");
  await dlg.getByRole("button", { name: "Add person" }).click();
  await expect(dlg).toHaveCount(0);
  await page.getByLabel("Search").fill(name);
  await expect(page.getByRole("table", { name: "People records" })).toContainText(name);
  await page.getByRole("button", { name: `Delete ${name}` }).click();
  const del = page.getByRole("button", { name: "Delete permanently" });
  await expect(del).toBeDisabled();
  await page.getByRole("dialog").getByLabel(`Type ${name} to confirm`).fill(name);
  await del.click();
  await expect(page.getByTestId("toast").last()).toContainText("deleted");
});

test("HR: screening fills the board and flags the hostile CV for review", async ({ page }) => {
  await signIn(page, "hr");
  await page.goto("/hr");
  // Since 0.6.0 screening lives in the Recruitment tab and needs the role to screen against.
  await page.getByRole("tab", { name: "Recruitment" }).click();
  await page.getByLabel("Role").fill("Python Developer");
  await page.getByRole("button", { name: "Screen CVs" }).click();
  const board = page.getByTestId("candidates-board");
  // The same person can have a card per role screened before, so check the newest one, at the top.
  const hostile = board.getByTestId("candidate-card").filter({ hasText: "Alex Example" }).first();
  await expect(hostile).toContainText("Needs review", { timeout: 45_000 });
  await expect(board).toContainText("Sara Khan");
});

test("Documents: summary is labeled Simulated without a model", async ({ page }) => {
  await signIn(page, "documents");
  await page.goto("/documents");
  await page.getByRole("button", { name: /Leave_Policy/ }).click();
  await page.getByRole("button", { name: "Summarize" }).click();
  const s = page.getByTestId("doc-summary");
  await expect(s).toContainText("20 working days");
  await expect(s.getByTestId("simulated")).toBeVisible();
});

test("Communications: the hostile message is marked suspicious", async ({ page }) => {
  await signIn(page, "admin");
  await page.goto("/communications");
  await expect(page.getByTestId("inbox")).toContainText("Suspicious");
});

test("Finance: purchase requests, advances, invoices and certificates have their own tabs", async ({ page }) => {
  await signIn(page, "finance");
  await page.goto("/finance");
  for (const [tab, panel] of [["Purchase requests", "Purchase requests"], ["Advances", "Salary advances and loans"],
    ["Tax invoices", "Sales tax invoices"], ["Salary certificates", "Salary and tax certificates"]]) {
    await page.getByRole("tab", { name: tab }).click();
    await expect(page.getByRole("heading", { name: panel })).toBeVisible();
  }
  await page.getByRole("tab", { name: "Purchase requests" }).click();
  await expect(page.getByRole("table", { name: "Purchase budgets" })).toContainText("IT");
});

test("HR: employee documents and policy acknowledgements are tabs of the HR page", async ({ page }) => {
  await signIn(page, "hr");
  await page.goto("/hr");
  await page.getByRole("tab", { name: "Employee documents" }).click();
  await expect(page.getByRole("heading", { name: "Filed documents" })).toBeVisible();
  await expect(page.getByRole("combobox", { name: "Document", exact: true })).toContainText("CNIC copy");
  await page.getByRole("tab", { name: "Policy acknowledgements" }).click();
  await expect(page.getByText("Send the new leave policy to everyone")).toBeVisible();
});
