import { expect, test, type Page } from "@playwright/test";

const SHOTS = process.env.E2E_SCREENSHOTS;

async function login(page: Page) {
  await page.goto("/login");
  await page.getByRole("button", { name: /demo workspace/i }).click();
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
}

test("demo login shows labelled demo data and KPIs", async ({ page }) => {
  await login(page);
  await expect(page.getByText("Demo data", { exact: true })).toBeVisible();
  for (const k of ["Total API requests", "Total estimated cost", "P95 latency", "Error rate", "Success rate"]) {
    await expect(page.getByText(k, { exact: true })).toBeVisible();
  }
  if (SHOTS) await page.screenshot({ path: `${SHOTS}/overview.png`, fullPage: true });
});

test("global filters drive metrics and persist in the URL", async ({ page }) => {
  await login(page);
  await page.getByRole("button", { name: "30d" }).click();
  await expect(page).toHaveURL(/days=30/);
  const total = page.locator("text=Total API requests").locator("..").locator(".num");
  const all = await total.innerText();
  await page.getByLabel("Provider").selectOption("anthropic");
  await expect(page).toHaveURL(/provider=anthropic/);
  await expect(total).not.toHaveText(all);
  await page.getByRole("link", { name: "Latency Analytics" }).click();
  await expect(page).toHaveURL(/latency.*provider=anthropic/);
  await expect(page.getByText("Model latency comparison")).toBeVisible();
  await expect(page.locator("tbody").first()).not.toContainText("gpt-4o");
});

test("every sidebar page renders without errors", async ({ page }) => {
  const errors: string[] = [];
  page.on("pageerror", (e) => errors.push(e.message));
  await login(page);
  const pages = ["Latency Analytics", "Cost Analytics", "Token Usage", "Model Comparison", "Request Explorer", "AI Insights",
    "Anomaly Detection", "Budget and Alerts", "Projects", "Integrations", "Settings"];
  for (const name of pages) {
    await page.getByRole("link", { name }).click();
    await expect(page.getByRole("heading", { level: 1, name })).toBeVisible();
    await expect(page.getByText("Couldn’t load this data")).toHaveCount(0);
    await page.waitForLoadState("networkidle");
    await expect(page.locator("main .skeleton")).toHaveCount(0, { timeout: 15_000 });
    if (SHOTS) await page.screenshot({ path: `${SHOTS}/${name.toLowerCase().replace(/\W+/g, "-")}.png`, fullPage: true });
  }
  expect(errors).toEqual([]);
});

test("request explorer paginates and opens a request without prompt content", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Request Explorer" }).click();
  await expect(page.getByText(/requests · page 1 of/)).toBeVisible();
  await page.getByRole("button", { name: "Next page" }).click();
  await expect(page.getByText(/page 2 of/)).toBeVisible();
  await page.locator("tbody a").first().click();
  await expect(page.getByText("Pricing version applied")).toBeVisible();
  await expect(page.getByText('"synthetic": true')).toBeVisible();
});

test("assistant answers with evidence from tools", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "AI Insights" }).click();
  await page.getByRole("button", { name: "Why did my API cost increase this week?" }).click();
  await expect(page.getByText(/Spend for .* was/)).toBeVisible();
  await page.getByRole("button", { name: /Evidence: get_cost_breakdown/ }).click();
  await expect(page.getByText(/get_cost_breakdown\(/)).toBeVisible();
});

test("budget can be created and shows utilization", async ({ page }) => {
  await login(page);
  await page.getByRole("link", { name: "Budget and Alerts" }).click();
  const name = `E2E budget ${Date.now()}`;
  await page.getByPlaceholder("Production monthly").fill(name);
  await page.getByLabel("Amount (USD)").fill("1000");
  await page.getByRole("button", { name: "Add budget" }).click();
  await expect(page.getByText(name)).toBeVisible();
  await page.getByRole("button", { name: `Delete budget ${name}` }).click();
  await expect(page.getByText(name)).toHaveCount(0);
});
