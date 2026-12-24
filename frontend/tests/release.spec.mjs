import { test, expect } from "@playwright/test";

const history = Array.from({length:85}, (_,i) => ({
  date:new Date(Date.UTC(2025,0,1+i)).toISOString().slice(0,10), sp500:100+i, xlk:80+i, xle:200-i, gold:150+i
}));
const overview = {market_cards:[{name:"S&P 500",symbol:"sp500",price:184,change_1d:0.55,observed_on:history.at(-1).date}],
  macro:{}, sectors:[{sector:"Technology",symbol:"xlk"},{sector:"Energy",symbol:"xle"}]};
test.beforeEach(async ({page}) => {
  await page.route("**/api/**",route => route.fulfill({json:route.request().url().endsWith("history") ? history : overview}));
});

test("market detail, watchlist persistence and sector ranking use matching history", async ({page}) => {
  await page.goto("/");
  await page.getByText("Star assets to follow them here").click();
  await page.getByRole("button",{name:"☆ S&P 500"}).click();
  await page.reload();
  await expect(page.getByRole("button",{name:"Remove S&P 500"})).toBeVisible();
  await page.getByRole("button",{name:"View S&P 500 history"}).click();
  await page.getByText("Compare with gold").click();
  await expect(page.getByLabel("Comparison asset")).toHaveValue("gold");
  await page.goto("/sectors");
  await page.getByText("Ranked list").click();
  await page.getByLabel("Rank sectors").selectOption("-1");
  await expect(page.locator(".mover-row").first()).toContainText("Energy");
  await page.getByRole("button",{name:/Technology/}).click();
  await expect(page.getByRole("dialog")).toContainText("S&P 500 over the same dates");
  await expect(page.getByRole("dialog")).toContainText("14.69%");
  await page.getByRole("dialog").getByRole("button",{name:"1Y",exact:true}).click();
  await expect(page.getByText("Insufficient history for this period")).toBeVisible();
});

test("historical evidence is navigable on mobile", async ({page}) => {
  await page.setViewportSize({width:390,height:844});
  await page.goto("/performance");
  await expect(page.getByText(/3 of 12 targets/)).toBeVisible();
  await page.getByLabel("Performance target").selectOption("Oil");
  await expect(page.getByText("173.177%")).toBeVisible();
  expect(await page.locator("main").evaluate(el => el.scrollWidth <= el.clientWidth + 1)).toBe(true);
});
