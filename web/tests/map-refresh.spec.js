import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

const ORIGIN = "http://map.test";
const SHELL = readFileSync(new URL("fixtures/map.html", import.meta.url), "utf8");
// The two scripts the published page inlines, in its order.
const SCRIPT = ["web/files/theme.js", "west_marches/web/page.js"]
  .map((path) => readFileSync(new URL(`../../camosur/brain/${path}`, import.meta.url), "utf8"))
  .join("");

async function serve(page) {
  const served = { cards: "first", meta: "1 hex", fetches: 0, errors: [] };
  page.on("pageerror", (error) => served.errors.push(error.message));
  await page.route(`${ORIGIN}/**`, (route) => {
    const request = route.request();
    if (request.url().endsWith("/page.js")) {
      return route.fulfill({ contentType: "text/javascript", body: SCRIPT });
    }
    if (request.resourceType() === "fetch") served.fetches += 1;
    return route.fulfill({
      contentType: "text/html",
      body: SHELL.replace("$cards", () => served.cards).replace("$meta", () => served.meta),
    });
  });
  await page.goto(`${ORIGIN}/map.html`);
  return served;
}

// One fetch-and-swap, without waiting out the poll period.
async function refreshNow(page, served) {
  const before = served.fetches;
  const answered = page.waitForResponse((response) => response.url().endsWith("/map.html"));
  await setVisibility(page, "visible");
  await (await answered).finished();
  await expect.poll(() => served.fetches).toBeGreaterThan(before);
  await page.waitForTimeout(100);
}

function setVisibility(page, state) {
  return page.evaluate((value) => {
    Object.defineProperty(document, "visibilityState", { configurable: true, get: () => value });
    document.dispatchEvent(new Event("visibilitychange"));
  }, state);
}

test("a changed page is swapped in within 6 s", async ({ page }) => {
  const served = await serve(page);
  served.cards = "second";
  await expect.soft(page.locator("main.cards")).toContainText("second", { timeout: 6000 });
  expect(served.errors).toEqual([]);
});

test("a hidden page does not fetch and a shown one fetches at once", async ({ page }) => {
  const served = await serve(page);
  await setVisibility(page, "hidden");
  await page.waitForTimeout(6000);
  expect(served.fetches).toBe(0);
  await setVisibility(page, "visible");
  await expect.soft.poll(() => served.fetches, { timeout: 1000 }).toBe(1);
  expect(served.errors).toEqual([]);
});

test("an unchanged page with an open list is left alone", async ({ page }) => {
  const served = await serve(page);
  await page.locator("summary").click();
  await page.evaluate(() => (window.kept = document.querySelector("details")));
  await refreshNow(page, served);
  expect(await page.evaluate(() => window.kept.isConnected)).toBe(true);
});

test("an update keeps the open list, its focus and the scroll position", async ({ page }) => {
  const served = await serve(page);
  await page.locator("summary").click();
  await page.evaluate(() => window.scrollTo(0, 300));
  served.cards = "second";
  await refreshNow(page, served);
  await expect(page.locator("main.cards")).toContainText("second");
  await expect(page.locator("details")).toHaveAttribute("open", "");
  await expect(page.locator("summary")).toBeFocused();
  expect(await page.evaluate(() => window.scrollY)).toBe(300);
});

test("the header count follows the update", async ({ page }) => {
  const served = await serve(page);
  served.meta = "2 hexes";
  served.cards = "second";
  await refreshNow(page, served);
  await expect(page.locator("header .meta")).toHaveText("2 hexes");
});
