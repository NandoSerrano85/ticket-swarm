// The chart shows the real numbers, in a bar and in text, and the page stays fast.
import { readFileSync } from "node:fs";
import { app, attempt, expect, finish, here, open, sideways, swarmCheck } from "./lib.mjs";

const swaps = JSON.parse(readFileSync(`${here}data/swaps.json`, "utf8"));
const months = Object.keys(swaps);
const most = Math.max(...Object.values(swaps));
const base = await app("data");

for (const size of ["narrow", "desktop"]) {
  const tab = await open(base, "/about.html", size);
  await attempt(`the chart at ${size}`, async () => {
    await tab.locator("[data-month]").first().waitFor({ state: "attached" });
    expect((await tab.getByRole("heading", { name: "Swaps by month" }).count()) === 1, "there is no heading `Swaps by month`");
    const bars = await tab.locator("[data-month]").evaluateAll((all) => all.map((e) => [e.dataset.month, e.getBoundingClientRect().height]));
    expect(JSON.stringify(bars.map((b) => b[0])) === JSON.stringify(months), `the bars are for ${bars.map((b) => b[0]).join(", ")}`);
    const tallest = Math.max(...bars.map((b) => b[1]));
    expect(tallest >= 40, `the tallest bar is ${Math.round(tallest)} px high`);
    for (const [month, height] of bars)
      expect(Math.abs(height / tallest - swaps[month] / most) <= 0.03, `the bar of ${month} is ${Math.round((height / tallest) * 100)}% of the tallest, and its number is ${Math.round((swaps[month] / most) * 100)}% of the highest`);
    const text = await tab.locator("body").innerText();
    const missing = Object.values(swaps).filter((n) => n > 0 && !new RegExp(`(^|\\D)${n}(\\D|$)`).test(text));
    expect(!missing.length, `these numbers are not in the text of the page: ${missing.join(", ")}`);
    expect(!(await sideways(tab)), `at ${size} the whole page scrolls sideways`);
  });
  await tab.context().close();
}
swarmCheck(["/about.html"], "data");
await finish();
