// A refused offer says what is wrong where people can see it, and where a screen reader will read it.
import { app, attempt, expect, finish, open, swarmCheck } from "./lib.mjs";

const SEED = "Give the seed a name.";
const PACKETS = "Packets must be a whole number from 1 to 20.";
const send = "role=button[name=/add to the list/i]";
const base = await app();

// What a screen reader gets for each message: is it in a part that is read when it changes, and which fields is it tied to?
const heard = (tab, messages) =>
  tab.evaluate((messages) => {
    const fields = [...document.querySelectorAll("input, select, textarea")];
    const said = (field) =>
      ["aria-describedby", "aria-errormessage"]
        .flatMap((a) => (field.getAttribute(a) || "").split(/\s+/))
        .map((id) => (id && document.getElementById(id) ? document.getElementById(id).textContent : ""))
        .join(" ");
    const wrong = fields.filter((f) => messages.some((m) => said(f).includes(m)));
    return {
      live: messages.map((m) => {
        const at = [...document.querySelectorAll("body *")].filter((e) => e.textContent.includes(m)).pop();
        return !!(at && at.closest('[role="alert"], [role="status"], [aria-live="assertive"], [aria-live="polite"]'));
      }),
      tied: messages.map((m) => fields.filter((f) => said(f).includes(m)).map((f) => f.name || f.id)),
      focus: document.activeElement === wrong[0] ? wrong[0].name || wrong[0].id : "",
      // nothing else to type in may sit between a message and its field
      near: messages.map((m, n) => {
        const at = [...document.querySelectorAll("body *")].filter((e) => e.textContent.includes(m)).pop();
        const field = document.getElementById(["seed", "packets"][n]);
        if (!at || !field) return false;
        const first = at.compareDocumentPosition(field) & Node.DOCUMENT_POSITION_FOLLOWING ? at : field;
        const last = first === at ? field : at;
        return !fields.some((f) => f !== field && first.compareDocumentPosition(f) & Node.DOCUMENT_POSITION_FOLLOWING && f.compareDocumentPosition(last) & Node.DOCUMENT_POSITION_FOLLOWING);
      }),
    };
  }, messages);

const tab = await open(base, "/offer.html", "phone");
await attempt("a refused offer", async () => {
  await tab.getByLabel("Packets").fill("lots");
  await tab.getByLabel("Your name").fill("Ada Okafor");
  await tab.locator(send).click();
  await tab.getByText(SEED).waitFor();
  expect(await tab.getByText(PACKETS).isVisible(), `"${PACKETS}" is not shown`);
  expect((await tab.getByText("Tell us who offers it.").count()) === 0, "a field that is right has a message");
  expect((await tab.getByLabel("Packets").inputValue()) === "lots" && (await tab.getByLabel("Your name").inputValue()) === "Ada Okafor", "what was typed is gone");
  expect(new URL(tab.url()).pathname === "/offer.html", "the visitor was sent away from the form");
  const got = await heard(tab, [SEED, PACKETS]);
  expect(got.near.every(Boolean), "a message is not next to its field");
  const read = got.live.every(Boolean) || (got.focus === "seed" && got.tied[0].includes("seed") && got.tied[1].includes("packets"));
  expect(read, "a screen reader is not told: the messages are in no part that is read out when it changes, and focus is not on the first wrong field with each message tied to its field");
});
await attempt("the offer sent again", async () => {
  await tab.getByLabel("Seed").fill("Leek");
  await tab.locator(send).click();
  await tab.getByText(SEED).waitFor({ state: "hidden" });
  expect(await tab.getByText(PACKETS).isVisible(), "the message of the field that is still wrong went away");
  await tab.getByLabel("Packets").fill("3");
  await tab.locator(send).click();
  await tab.waitForURL(base + "/");
  await tab.getByText("Leek").waitFor();
});
await tab.context().close();
swarmCheck(["/offer.html", { path: "/offer.html", name: "the form with errors", steps: [{ click: send }, { wait: `text=${SEED}` }] }]);
await finish();
