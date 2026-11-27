import { expect, test, type Page } from "@playwright/test";

async function signIn(page: Page) {
  const email = process.env.DEMO_EMAIL;
  const password = process.env.DEMO_PASSWORD;
  if (!email || !password)
    throw new Error("Set DEMO_EMAIL and DEMO_PASSWORD for Playwright");
  await page.goto("/");
  await page.getByLabel("Email").fill(email);
  await page.getByLabel("Password").fill(password);
  await page.getByRole("button", { name: "Sign in" }).click();
  await expect(page.getByRole("heading", { name: "Workflows" })).toBeVisible();
}

test("create, validate, edit, publish, and run a visual workflow", async ({
  page,
}) => {
  const workflowName = `E2E workflow ${Date.now()}`;
  await signIn(page);
  await page.getByRole("button", { name: "New workflow" }).click();
  await page.getByLabel("Name", { exact: true }).fill(workflowName);
  await page.getByRole("button", { name: "Create workflow" }).click();
  await page.getByRole("button", { name: "Validate" }).click();
  await expect(page.getByRole("alert")).toContainText("exactly one trigger");
  await page.getByRole("button", { name: "Manual Trigger" }).click();
  await page.getByRole("button", { name: "Transform" }).click();

  const nodes = page.locator(".react-flow__node");
  await expect(nodes).toHaveCount(2);
  await nodes.filter({ hasText: "Transform" }).click();
  await page.getByLabel("Expression", { exact: true }).fill("message");
  const source = nodes
    .filter({ hasText: "Manual Trigger" })
    .locator(".react-flow__handle.source");
  const target = nodes
    .filter({ hasText: "Transform" })
    .locator(".react-flow__handle.target");
  const from = await source.boundingBox();
  const to = await target.boundingBox();
  if (!from || !to) throw new Error("Node handles are not visible");
  await page.mouse.move(from.x + from.width / 2, from.y + from.height / 2);
  await page.mouse.down();
  await page.mouse.move(to.x + to.width / 2, to.y + to.height / 2, {
    steps: 18,
  });
  await page.mouse.up();
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);

  await page.getByRole("button", { name: "Save", exact: true }).click();
  await expect(page.getByText("Draft saved")).toBeVisible();
  await page.reload();
  await expect(page.locator(".react-flow__edge")).toHaveCount(1);
  await page.getByRole("button", { name: "Publish", exact: true }).click();
  await expect(
    page.getByText("Published v1", { exact: true }).first(),
  ).toBeVisible();
  await page.getByRole("button", { name: "Run", exact: true }).click();
  await page
    .getByLabel("Input JSON")
    .fill('{"message":"Verified by Playwright"}');
  await page.getByRole("button", { name: "Run workflow", exact: true }).click();
  await expect(page.getByRole("heading", { name: workflowName })).toBeVisible();
  await expect(
    page.locator(".execution-summary").getByText("Succeeded"),
  ).toBeVisible({ timeout: 15_000 });
  await page
    .getByRole("combobox", { name: "Node", exact: true })
    .selectOption({ index: 2 });

  await expect(page.locator("pre").last()).toHaveText(
    '"Verified by Playwright"',
  );
  await expect(page.getByText("Attempt 1")).toBeVisible();
  await page.getByRole("button", { name: "Rerun workflow" }).click();
  await expect(
    page.locator(".execution-summary").getByText("Succeeded"),
  ).toBeVisible({ timeout: 15_000 });
  await page.getByRole("link", { name: "Workflows", exact: true }).click();
  await page
    .getByRole("button", { name: `Delete ${workflowName}`, exact: true })
    .click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Delete workflow", exact: true })
    .click();
  await expect(
    page.getByRole("link", { name: workflowName, exact: true }),
  ).toHaveCount(0);
});

test("show the seeded demo and capture real application screens", async ({
  page,
}) => {
  await signIn(page);
  const image = async (name: string) => {
    if (process.env.FLOWFORGE_CAPTURE === "1") {
      await page.screenshot({
        path: `../docs/screenshots/${name}.png`,
        animations: "disabled",
      });
    }
  };
  const demo = page.getByRole("link", { name: "Service Health Monitor" });
  await expect(demo).toBeVisible();
  await image("workflows");
  await demo.click();
  await expect(page.locator(".react-flow__node")).toHaveCount(8);
  await expect(page.locator(".react-flow__edge")).toHaveCount(9);
  await page
    .locator(".react-flow__node")
    .filter({ hasText: "Condition" })
    .click();
  await image("workflow-editor");

  const token = process.env.DEMO_WEBHOOK_TOKEN;
  if (!token) throw new Error("Set DEMO_WEBHOOK_TOKEN for Playwright");
  await page.getByRole("button", { name: "Webhook", exact: true }).click();
  const endpoint = await page.getByLabel("Endpoint").inputValue();
  const response = await page.request.post(endpoint, {
    headers: { "X-Webhook-Token": token },
    data: { source: "playwright" },
  });
  expect(response.status()).toBe(202);
  const execution = await response.json();
  await page.goto(`/executions/${execution.id}`);
  await expect(
    page.locator(".execution-summary").getByText("Succeeded"),
  ).toBeVisible({ timeout: 20_000 });
  await page
    .getByRole("combobox", { name: "Node", exact: true })
    .selectOption("summary");
  await expect(page.locator("pre").last()).toContainText('"healthy": 3');
  await page
    .getByRole("combobox", { name: "Node", exact: true })
    .selectOption("catalog");
  await expect(page.getByText("Attempt 1")).toBeVisible();
  await image("execution-details");
  await page
    .getByRole("combobox", { name: "Node", exact: true })
    .selectOption("alert");
  await expect(
    page.locator(".run-inspector").getByText("Skipped"),
  ).toBeVisible();
  await image("service-health-monitor");
  await page.getByRole("link", { name: "Credentials" }).click();
  await expect(
    page.getByRole("button", { name: "Demo Telegram", exact: true }),
  ).toBeVisible();
  await image("credentials");
  const name = `E2E credential ${Date.now()}`;
  await page
    .getByRole("button", { name: "Add credential", exact: true })
    .click();
  await page.getByRole("dialog").getByLabel("Name", { exact: true }).fill(name);
  await page
    .getByRole("dialog")
    .getByLabel("Secret", { exact: true })
    .fill("browser-test-value");
  await page
    .getByRole("button", { name: "Save credential", exact: true })
    .click();
  await page.getByRole("button", { name, exact: true }).click();
  await expect(
    page.getByLabel("New secret (optional)", { exact: true }),
  ).toHaveValue("");
  await page
    .getByRole("dialog")
    .getByLabel("Name", { exact: true })
    .fill(`${name} updated`);
  await page
    .getByRole("button", { name: "Save credential", exact: true })
    .click();
  await page
    .getByRole("button", { name: `Delete ${name} updated`, exact: true })
    .click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Delete credential", exact: true })
    .click();
  await expect(
    page.getByRole("button", { name: `${name} updated`, exact: true }),
  ).toHaveCount(0);
});

test("verify compact navigation in a mobile viewport", async ({ page }) => {
  await page.setViewportSize({ width: 375, height: 812 });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await signIn(page);
  for (const item of ["Executions", "Credentials", "Workflows"]) {
    await page.getByRole("link", { name: item, exact: true }).click();
    await expect(page.getByRole("heading", { name: item })).toBeVisible();
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth),
    ).toBe(375);
  }
});
