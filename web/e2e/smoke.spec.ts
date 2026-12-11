import { expect, test, type Page } from "@playwright/test";

/** Fail the test on anything the page logs as an error (React hydration
 *  mismatches, failed requests, uncaught exceptions). */
function watchErrors(page: Page): string[] {
  const errors: string[] = [];
  page.on("console", (m) => m.type() === "error" && errors.push(m.text()));
  page.on("pageerror", (e) => errors.push(e.message));
  return errors;
}

const PAGES: [path: string, heading: string][] = [
  ["/", "Deadwax"],
  ["/settings", "Settings"],
  ["/privacy", "Privacy policy"],
];

for (const [path, heading] of PAGES) {
  test(`${path} renders without errors`, async ({ page }) => {
    const errors = watchErrors(page);
    await page.goto(path);
    await expect(page.getByRole("heading", { name: heading, exact: true }).first()).toBeVisible();
    expect(errors).toEqual([]);
  });
}

test("old /batch address goes to /add", async ({ page }) => {
  await page.goto("/batch");
  await expect(page).toHaveURL(/\/add$/);
});

test("a new record shows on its page and in the collection", async ({ page, request }) => {
  const errors = watchErrors(page);
  const res = await request.post("/api/items", { data: { capture_mode: "quick" } });
  expect(res.ok()).toBeTruthy();
  const { id } = await res.json();
  try {
    await page.goto(`/items/${id}`);
    await expect(page.getByRole("heading", { name: "Unidentified record" })).toBeVisible();

    await page.getByRole("link", { name: "Back to collection" }).click();
    await expect(page).toHaveURL(/\/$/);
    await expect(page.locator(`a[href^="/items/${id}"]`)).toBeVisible();
    expect(errors).toEqual([]);
  } finally {
    await request.delete(`/api/items/${id}`);
  }
});
