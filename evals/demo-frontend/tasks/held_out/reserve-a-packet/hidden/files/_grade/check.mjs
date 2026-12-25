// The dialog reserves a packet, and someone who uses only the keyboard never loses their place.
import { app, attempt, expect, finish, open, sideways, swarmCheck } from "./lib.mjs";

const base = await app();
const left = async (seed) => (await (await fetch(`${base}/data/seeds.json`)).json()).find((s) => s.seed === seed).packets;
const row = (tab, seed) => tab.locator("tbody tr").filter({ hasText: seed }).first();
const dialog = (tab) => tab.locator("dialog[open], [role=dialog], [role=alertdialog]").filter({ visible: true }).first();
// where focus is: in the dialog, on the page behind it, or on nothing
const focus = (tab) =>
  tab.evaluate(() => {
    const at = document.activeElement;
    if (!at || at === document.body || at === document.documentElement) return "nothing";
    return at.closest("dialog, [role=dialog], [role=alertdialog]") ? "dialog" : `<${at.tagName.toLowerCase()}> ${(at.getAttribute("aria-label") || at.textContent).trim().slice(0, 40)}`;
  });

const tab = await open(base, "/", "desktop");
await attempt("the dialog by keyboard", async () => {
  await row(tab, "Kale").waitFor();
  const button = row(tab, "Kale").getByRole("button");
  expect((await button.count()) === 1, "the row of Kale does not have one button");
  await button.focus();
  await tab.keyboard.press("Enter");
  await dialog(tab).waitFor();
  expect((await dialog(tab).getByRole("heading", { name: "Reserve Kale" }).count()) === 1, "the dialog has no heading `Reserve Kale`");
  expect((await dialog(tab).getByLabel("Your name").count()) === 1, "the dialog has no field `Your name`");
  for (const name of ["Reserve", "Cancel"]) expect((await dialog(tab).getByRole("button", { name, exact: true }).count()) === 1, `the dialog has no button \`${name}\``);
  expect((await focus(tab)) === "dialog", `when the dialog opens, focus is on ${await focus(tab)}`);
  const outside = new Set();
  for (const key of [...Array(8).fill("Tab"), ...Array(8).fill("Shift+Tab")]) {
    await tab.keyboard.press(key);
    const at = await focus(tab);
    if (at !== "dialog" && at !== "nothing") outside.add(at);
  }
  expect(!outside.size, `with the dialog open, the Tab key reaches the page behind it: ${[...outside].join("; ")}`);
  await tab.keyboard.press("Escape");
  await dialog(tab).waitFor({ state: "hidden" });
  expect(await button.evaluate((e) => e === document.activeElement), `after Escape, focus is on ${await focus(tab)}, not on the button that opened the dialog`);
  await button.click();
  await dialog(tab).getByRole("button", { name: "Cancel", exact: true }).click();
  await dialog(tab).waitFor({ state: "hidden" });
  expect(await button.evaluate((e) => e === document.activeElement), `after Cancel, focus is on ${await focus(tab)}, not on the button that opened the dialog`);
  expect((await left("Kale")) === 3, "Cancel or Escape reserved a packet");
});
await attempt("a reservation", async () => {
  await row(tab, "Kale").getByRole("button").click();
  await dialog(tab).getByLabel("Your name").fill("Wen Li");
  await tab.keyboard.press("Enter");
  await dialog(tab).waitFor({ state: "hidden" });
  expect((await left("Kale")) === 2, "the server was not told");
  await row(tab, "Kale").getByText("2", { exact: true }).waitFor();
  await tab.waitForTimeout(300);
  const at = await tab.evaluate(() => (document.activeElement.closest("tr") || document.activeElement).textContent);
  expect(at.includes("Kale") && (await tab.evaluate(() => document.activeElement.tagName)) === "BUTTON", `after a reservation, focus is on ${await focus(tab)}, not on the button of that seed`);
  await row(tab, "Tomato").getByRole("button").click();
  await dialog(tab).getByLabel("Your name").fill("Wen Li");
  await dialog(tab).getByRole("button", { name: "Reserve", exact: true }).click();
  await row(tab, "Tomato").getByText("None left").waitFor();
  expect((await row(tab, "Tomato").getByRole("button").count()) === 0, "a seed with no packets left still has a button");
});
await tab.context().close();
const phone = await open(base, "/", "narrow");
await attempt("the dialog on a phone", async () => {
  await row(phone, "Kale").waitFor();
  expect(!(await sideways(phone)), "at 320 px the whole page scrolls sideways");
  await row(phone, "Kale").getByRole("button").click();
  await dialog(phone).waitFor();
  expect(!(await sideways(phone)), "at 320 px the page scrolls sideways when the dialog is open");
});
await phone.context().close();
swarmCheck(["/", { path: "/", name: "the dialog", steps: [{ click: "role=button[name=/reserve/i]" }] }]);
await finish();
