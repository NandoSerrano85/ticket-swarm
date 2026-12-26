// Everyone's name is in the list, and a very long one can still be read on every screen.
import { readFileSync } from "node:fs";
import { app, attempt, cut, expect, finish, here, open, SIZES, sideways, swarmCheck } from "./lib.mjs";

const seeds = JSON.parse(readFileSync(`${here}data/seeds.json`, "utf8"));
const long = seeds.map((s) => s.member).filter((m) => m.length > 70);
const base = await app("data");

for (const size of Object.keys(SIZES)) {
  const tab = await open(base, "/", size);
  await attempt(`the list at ${SIZES[size][0]} px`, async () => {
    await tab.locator("tbody tr").first().waitFor();
    const heads = (await tab.locator("thead th").allTextContents()).map((x) => x.trim().toLowerCase());
    const at = heads.indexOf("offered by");
    expect(at > heads.indexOf("seed") && at < heads.indexOf("packets"), `the columns are ${heads.join(", ")}`);
    for (const s of seeds) {
      const row = tab.locator("tbody tr").filter({ hasText: s.seed }).first();
      const cells = (await row.locator("th, td").allTextContents()).map((x) => x.trim());
      expect(cells.includes(s.member), `the row of ${s.seed} does not say ${s.member}`);
    }
    expect(!(await sideways(tab)), `at ${SIZES[size][0]} px the whole page scrolls sideways`);
    for (const name of long) {
      const why = await cut(tab, name);
      expect(!why, `at ${SIZES[size][0]} px a name of ${name.length} letters cannot be read: ${why}`);
    }
  });
  await tab.context().close();
}
swarmCheck(["/"], "data");
await finish();
