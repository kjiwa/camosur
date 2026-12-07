import { readFileSync } from "node:fs";
import { expect, test } from "@playwright/test";

const ORIGIN = "http://map.test";
const SHELL = readFileSync(new URL("fixtures/map.html", import.meta.url), "utf8");
const SCRIPT = readFileSync(
  new URL("../../brain/west_marches/web/page.js", import.meta.url),
  "utf8",
);

async function serve(page) {
  const served = { cards: "first", fetches: 0, errors: [] };
  page.on("pageerror", (error) => served.errors.push(error.message));
  await page.route(`${ORIGIN}/**`, (route) => {
    const request = route.request();
    if (request.url().endsWith("/page.js")) {
      return route.fulfill({ contentType: "text/javascript", body: SCRIPT });
    }
    if (request.resourceType() === "fetch") served.fetches += 1;
    return route.fulfill({
      contentType: "text/html",
      body: SHELL.replace("$cards", () => served.cards),
    });
  });
  await page.goto(`${ORIGIN}/map.html`);
  return served;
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
  await expect.soft(page.locator("main.cards")).toHaveText("second", { timeout: 6000 });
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
