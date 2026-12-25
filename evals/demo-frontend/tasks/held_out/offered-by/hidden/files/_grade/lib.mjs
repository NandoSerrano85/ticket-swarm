// Shared by the hidden tests of the frontend exam. It starts the app, opens it in a real browser, and runs the swarm's own
// browser check. SWARM_ROOT is the swarm's folder: ui-check.mjs and ui-tools/ are in it. UI_BROWSER may name a Chrome.
import { spawn, spawnSync } from "node:child_process";
import { mkdtempSync, rmSync } from "node:fs";
import { createRequire } from "node:module";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { resolve } from "node:path";

const root = process.env.SWARM_ROOT || "";
const tools = process.env.UI_TOOLS || resolve(root, "ui-tools");
export const here = new URL(".", import.meta.url).pathname;
export const SIZES = { narrow: [320, 640], phone: [360, 740], tablet: [768, 1024], desktop: [1440, 900] };
const wrong = [];
const servers = [];
let chrome;

export function expect(ok, what) {
  if (!ok) wrong.push(what);
  return ok;
}

function setup(why) {
  console.log(`SETUP: ${why}`);
  process.exit(5);
}

/** The app on a free port, with the data folder given. Returns its address. */
export async function app(data = "") {
  for (let again = 0; again < 3; again++) {
    // another program may take the port between the question and the start, so ask again
    const port = await new Promise((ok) => {
      const s = createServer().listen(0, "127.0.0.1", () => {
        const p = s.address().port;
        s.close(() => ok(p));
      });
    });
    const server = spawn("python3", ["-B", "serve.py", String(port), ...(data ? [resolve(here, data)] : [])], { stdio: "ignore" });
    servers.push(server);
    const base = `http://127.0.0.1:${port}`;
    for (let n = 0; n < 100 && server.exitCode === null; n++) {
      if (await fetch(base).then(() => true, () => false)) return base;
      await new Promise((r) => setTimeout(r, 100));
    }
  }
  expect(false, "the app did not start with `python3 serve.py <port>`");
  await finish();
}

/** A new tab at one of SIZES. */
export async function open(base, path, size = "desktop") {
  if (!chrome) {
    try {
      const need = createRequire(resolve(tools, "package.json"));
      chrome = await need("playwright").chromium.launch(process.env.UI_BROWSER ? { executablePath: process.env.UI_BROWSER } : {});
    } catch (e) {
      setup(`no browser to grade with in ${tools}. ${e.message.split("\n")[0]}`);
    }
  }
  const [width, height] = SIZES[size];
  const tab = await (await chrome.newContext({ viewport: { width, height } })).newPage();
  tab.setDefaultTimeout(5000);
  await tab.goto(base + path, { waitUntil: "load" });
  await tab.waitForLoadState("networkidle").catch(() => {});
  return tab;
}

/** Run a step that a wrong answer may not be able to do. What it throws becomes a failure, not a crash. */
export async function attempt(what, step) {
  try {
    return await step();
  } catch (e) {
    expect(false, `${what}: ${e.message.split("\n")[0].slice(0, 200)}`);
  }
}

/** True if the page is wider than the screen. */
export const sideways = (tab) => tab.evaluate(() => document.documentElement.scrollWidth > document.documentElement.clientWidth + 1);

/** Where a text is cut off: the text itself, or something around it that hides what does not fit. '' if all of it can be reached. */
export const cut = (tab, text) =>
  tab.evaluate((text) => {
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    let found = null;
    for (let n = walker.nextNode(); n; n = walker.nextNode()) if (n.textContent.includes(text)) found = n.parentElement;
    if (!found) return "it is not on the page";
    if (!found.getClientRects().length) return "it is hidden";
    const room = document.documentElement.clientWidth;
    for (let e = found; e && e !== document.documentElement; e = e.parentElement) {
      const style = getComputedStyle(e);
      const hides = /hidden|clip/.test(style.overflowX) || (e === document.body && /hidden|clip/.test(getComputedStyle(document.documentElement).overflowX));
      if (hides && e.scrollWidth > e.clientWidth + 1) return `<${e.tagName.toLowerCase()}> hides what does not fit`;
      if (/auto|scroll/.test(style.overflowX) && e !== document.body) return ""; // its own scroll area
    }
    const box = found.getBoundingClientRect();
    return box.right > room + 1 || box.left < -1 ? "it runs off the side of the page" : "";
  }, text);

/** The swarm's browser check on these pages. Every problem it would reject is a failure here too. */
export function swarmCheck(pages, data = "") {
  if (wrong.length) return; // it takes the longest, and the work has failed already
  const out = mkdtempSync(resolve(tmpdir(), "ui-"));
  const start = `exec python3 -B serve.py {port}${data ? " " + resolve(here, data) : ""}`;
  const cfg = { start, pages, out, tools, modules: tools, minutes: 5 };
  if (process.env.UI_BROWSER) cfg.browser = process.env.UI_BROWSER;
  const r = spawnSync("node", [resolve(root, "ui-check.mjs")], { env: { ...process.env, UI_CHECK: JSON.stringify(cfg) }, encoding: "utf8" });
  rmSync(out, { recursive: true, force: true });
  const text = `${r.stdout || ""}${r.stderr || ""}`.trim();
  if (r.status !== 0 && r.status !== 1) setup(`the browser check could not run: ${text.slice(-300)}`);
  const found = text.split("\nLook at these by hand")[0].split("\nMeasured:")[0];
  expect(r.status === 0, `the browser check rejects it:\n${found.slice(0, 1200)}`);
}

export async function finish() {
  if (chrome) await chrome.close();
  for (const s of servers) s.kill();
  if (wrong.length) console.log("FAILED\n- " + wrong.join("\n- "));
  else console.log("ok");
  process.exit(wrong.length ? 1 : 0);
}
