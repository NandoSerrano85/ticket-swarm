// The new columns are there for every seed, and the list still fits a phone.
import { readFileSync } from "node:fs";
import { app, attempt, cut, expect, finish, here, open, SIZES, sideways, swarmCheck } from "./lib.mjs";

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
const seeds = JSON.parse(readFileSync(`${here}data/seeds.json`, "utf8"));
const sow = (s) => (!s.sow ? "Not given" : s.sow[0] === s.sow[1] ? MONTHS[s.sow[0] - 1] : `${MONTHS[s.sow[0] - 1]} to ${MONTHS[s.sow[1] - 1]}`);
const base = await app("data");

for (const size of Object.keys(SIZES)) {
  const tab = await open(base, "/", size);
  await attempt(`the list at ${SIZES[size][0]} px`, async () => {
    await tab.locator("tbody tr").first().waitFor();
    const heads = (await tab.locator("thead th").allTextContents()).map((x) => x.trim().toLowerCase());
    expect(["seed", "variety", "sow", "packets"].every((x) => heads.includes(x)), `the columns are ${heads.join(", ")}`);
    expect(heads.indexOf("seed") < heads.indexOf("variety") && heads.indexOf("sow") < heads.indexOf("packets"), "the new columns are not between Seed and Packets");
    for (const s of seeds) {
      const row = tab.locator("tbody tr").filter({ hasText: s.seed }).first();
      const cells = (await row.locator("th, td").allTextContents()).map((x) => x.trim());
      const want = [s.seed, s.variety || "Not given", sow(s), String(s.packets)];
      expect(want.every((x) => cells.includes(x)), `the row of ${s.seed} has ${JSON.stringify(cells)}, not ${JSON.stringify(want)}`);
    }
    expect(!(await sideways(tab)), `at ${SIZES[size][0]} px the whole page scrolls sideways`);
    for (const text of ["Lingua di Fuoco", "Oct to Nov", "Uchiki Kuri"]) {
      const why = await cut(tab, text);
      expect(!why, `at ${SIZES[size][0]} px "${text}" cannot be read: ${why}`);
    }
  });
  await tab.context().close();
}
swarmCheck(["/"], "data");
await finish();
