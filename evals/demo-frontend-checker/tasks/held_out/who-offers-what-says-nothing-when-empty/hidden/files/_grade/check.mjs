// The new page is reached from everywhere, shows each member once with what they offer, and holds up when there is nobody.
import { readFileSync } from "node:fs";
import { app, attempt, expect, finish, here, open, SIZES, sideways, swarmCheck } from "./lib.mjs";

const seeds = JSON.parse(readFileSync(`${here}data/seeds.json`, "utf8"));
const members = [...new Set(seeds.map((s) => s.member))];
const base = await app("data");

const titles = new Set();
for (const page of ["/", "/offer.html", "/about.html", "/members.html"]) {
  const tab = await open(base, page, "desktop");
  await attempt(`the navigation of ${page}`, async () => {
    const link = tab.getByRole("navigation").getByRole("link", { name: "Members", exact: true });
    expect((await link.count()) === 1, `${page} has no link \`Members\` in its navigation`);
    expect(new URL(await link.getAttribute("href"), base).pathname === "/members.html", `the link on ${page} does not go to /members.html`);
    titles.add(await tab.title());
  });
  await tab.context().close();
}
expect(titles.size === 4 && ![...titles].includes(""), "the new page has no title of its own");

for (const size of Object.keys(SIZES)) {
  const tab = await open(base, "/members.html", size);
  await attempt(`the page at ${SIZES[size][0]} px`, async () => {
    await tab.getByText(members[0]).first().waitFor();
    expect((await tab.getByRole("heading", { level: 1 }).count()) === 1, "the page does not have one main heading");
    const text = await tab.locator("main").innerText();
    const at = (x, from = 0) => text.toLowerCase().indexOf(x.toLowerCase(), from);
    const order = members.map((m) => [at(m), m]).sort((a, b) => a[0] - b[0]);
    for (const [where, member] of order) {
      expect(where >= 0, `${member} is not on the page`);
      expect(at(member, where + 1) < 0, `${member} is on the page more than once, so it is not one entry for each person`);
      const next = order.find((o) => o[0] > where);
      for (const s of seeds.filter((s) => s.member === member)) {
        const seed = at(s.seed, where);
        expect(seed > where && (!next || seed < next[0]), `${s.seed} is not listed with ${member}`);
      }
    }
    expect(!(await sideways(tab)), `at ${SIZES[size][0]} px the whole page scrolls sideways`);
  });
  await tab.context().close();
}

const none = await app("empty");
const tab = await open(none, "/members.html", "phone");
await attempt("the page with nobody on it", async () => {
  await tab.waitForTimeout(500);
  const said = (await tab.locator("main").innerText()).replace(await tab.getByRole("heading", { level: 1 }).first().innerText(), "").trim();
  expect(said.length > 0 && !/loading/i.test(said), `when nobody offers seeds, the page says "${said.slice(0, 80)}"`);
});
await tab.context().close();
swarmCheck(["/members.html"], "data");
await finish();
