#!/usr/bin/env node
// Opens a project's pages in a real browser and measures what code can measure: accessibility rules, keyboard focus,
// sideways scrolling, load speed and layout jumps, on phone, tablet and desktop. Run by frontend.py, never edited by bots.
// Settings arrive as JSON in UI_CHECK. Playwright and axe-core come from the project being checked.
import { spawn } from "node:child_process";
import { mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { createServer } from "node:net";
import { tmpdir } from "node:os";
import { resolve } from "node:path";

const cfg = { pages: ["/"], budget: {}, wait: 120, ...JSON.parse(process.env.UI_CHECK || "{}") };
const budget = { lcp_ms: 2500, cls: 0.1, blocking_ms: 200, js_kb: 300, ...cfg.budget };
const SIZES = [
  { name: "phone", width: 360, height: 740, touch: true },
  { name: "tablet", width: 768, height: 1024, touch: true },
  { name: "desktop", width: 1440, height: 900, touch: false },
];
const problems = [];
const facts = [];
const notes = []; // likely faults that need a person or the checker to decide
const spans = []; // when each speed test began and ended
// One speed test at a time on this machine. Chrome makes the slow phone by keeping the tab's processor busy three
// quarters of the time. So the tab needs a processor to itself: with other slowed tabs beside it on a small machine, a
// page with 1 KB of script was measured as blocked for over 200 ms. The lock is a file with its owner's number in it.
const LOCK = cfg.lock || resolve(tmpdir(), `ticket-swarm-speed-${process.getuid ? process.getuid() : ""}.lock`);
let held = false;
process.on("exit", () => held && rmSync(LOCK, { force: true }));
const ended = (pid) => {
  try {
    process.kill(pid, 0);
  } catch (e) {
    return e.code === "ESRCH";
  }
  return false;
};
const out = resolve(cfg.out || ".");
mkdirSync(out, { recursive: true });
if (cfg.out) for (const f of readdirSync(out)) if (f.endsWith(".png") || f === "report.json") rmSync(resolve(out, f)); // from an earlier run

// the project's own copy first, then the one the swarm keeps
let axePath, browser;
let trouble = "";
for (const dir of [cfg.modules || ".", cfg.tools].filter(Boolean)) {
  try {
    const need = createRequire(resolve(dir, "package.json"));
    axePath = need.resolve("axe-core/axe.min.js");
    browser = await need("playwright").chromium.launch(cfg.browser ? { executablePath: cfg.browser } : {});
    break;
  } catch (e) {
    trouble = e.message.split("\n")[0];
  }
}
if (!browser) {
  console.log(`SETUP: no browser to test with. ${trouble}\nAdd playwright and axe-core to ${cfg.modules || "."}, then run: npx playwright install chromium`);
  process.exit(5);
}

const port = await new Promise((ok) => {
  const s = createServer().listen(0, "127.0.0.1", () => {
    const p = s.address().port;
    s.close(() => ok(p));
  });
});
const base = (cfg.url || `http://127.0.0.1:${port}`).replace(/\/$/, "");
let server;
const stop = () => {
  try {
    if (server) process.kill(-server.pid, "SIGTERM");
  } catch {}
};
process.on("exit", stop);
for (const s of ["SIGINT", "SIGTERM"]) process.on(s, () => process.exit(4));
setTimeout(() => {
  console.log("SETUP: the interface check ran out of time");
  process.exit(4);
}, (cfg.minutes || 10) * 60000).unref();

let log = "";
if (cfg.start) {
  server = spawn("bash", ["-c", cfg.start.replaceAll("{port}", port)], { detached: true, env: { ...process.env, PORT: String(port) } });
  for (const s of [server.stdout, server.stderr]) s.on("data", (d) => (log = (log + d).slice(-1500)));
  const end = Date.now() + cfg.wait * 1000;
  for (;;) {
    if (server.exitCode !== null || Date.now() > end) {
      console.log(`SETUP: the app did not start.\n${log}`);
      process.exit(3);
    }
    if (await fetch(base, { redirect: "manual" }).then(() => true, () => false)) break;
    await new Promise((r) => setTimeout(r, 300));
  }
}

// kind and count let frontend.py tell a new problem from one that was there before
const say = (page, size, kind, text, count = 1) => problems.push({ page, size, kind, text, count });
const ask = (page, size, text) => notes.push({ page, size, text });
const lines = (list) => {
  // the same finding at three sizes is one line
  const seen = new Map();
  for (const p of list) {
    const key = `${p.page}\n${p.text}`;
    seen.set(key, [...(seen.get(key) || []), p.size]);
  }
  return [...seen].map(([key, sizes]) => key.replace("\n", ` (${[...new Set(sizes)].join(", ")}): `));
};
const ORDER = ["phone", "320px", "tablet", "desktop", "dark theme", "slow phone"];
const place = (x) => cfg.pages.findIndex((p) => [p, p.name || p.path, p.path].includes(x.page)) * 10 + ORDER.indexOf(x.size);
const inOrder = (list) => list.sort((a, b) => place(a) - place(b)); // the sizes run side by side
const LOGIN = /(^|[/_-])(log-?in|sign-?in|auth|sso)([/_-]|$)/i;

async function act(tab, steps = []) {
  for (const s of steps) {
    if (s.click) await tab.locator(s.click).first().click({ timeout: 5000 });
    if (s.fill) await tab.locator(s.fill[0]).first().fill(s.fill[1], { timeout: 5000 });
    if (s.press) await tab.keyboard.press(s.press);
    if (s.wait) await tab.locator(s.wait).first().waitFor({ timeout: 10000 });
  }
}

async function sideways(tab) {
  return tab.evaluate(() => {
    const room = document.documentElement.clientWidth;
    if (document.documentElement.scrollWidth <= room + 1) return "";
    const held = (e) => {
      for (let p = e.parentElement; p && p !== document.body; p = p.parentElement)
        if (/(auto|scroll|hidden|clip)/.test(getComputedStyle(p).overflowX)) return true;
      return false;
    };
    const wide = [...document.body.querySelectorAll("*")].find((e) => e.getBoundingClientRect().right > room + 1 && !held(e));
    return wide ? `<${wide.tagName.toLowerCase()}${wide.id ? "#" + wide.id : ""}${wide.classList[0] ? "." + wide.classList[0] : ""}>` : "the page";
  });
}

async function visit(page, label, file, size) {
  const ctx = await browser.newContext({ viewport: size, hasTouch: size.touch, isMobile: size.touch, reducedMotion: "reduce" });
  const tab = await ctx.newPage();
  const errors = [];
  const logged = [];
  const missing = new Set();
  tab.on("pageerror", (e) => errors.push(e.message.split("\n")[0]));
  tab.on("console", (m) => m.type() === "error" && !m.text().startsWith("Failed to load resource") && logged.push(m.text().split("\n")[0]));
  tab.on("response", (r) => {
    const kind = r.request().resourceType();
    if (r.status() >= 400 && ["script", "stylesheet", "image", "font"].includes(kind) && new URL(r.url()).origin === new URL(base).origin)
      missing.add(`${kind} ${new URL(r.url()).pathname.slice(0, 100)} answered ${r.status()}`);
  });
  try {
    const r = await tab.goto(base + page.path, { waitUntil: "load", timeout: 45000 });
    if (!r || r.status() >= 400) return say(label, size.name, "answer", `answered ${r ? r.status() : "nothing"}`, r && r.status() < 500 ? 1 : 2) // a crash is worse than a page that is not there;
    await tab.waitForLoadState("networkidle", { timeout: 8000 }).catch(() => {});
    const [asked, got] = [new URL(base + page.path).pathname, new URL(tab.url()).pathname];
    if (asked.replace(/\/$/, "") !== got.replace(/\/$/, "")) {
      if (LOGIN.test(got) && !LOGIN.test(asked)) return say(label, size.name, "login", `was sent to ${got}, so the page itself was not checked. Give it a way in that uses test data`);
      ask(label, size.name, `was sent to ${got}, and that is the page that was checked`);
    }
    await act(tab, page.steps);
    await tab.screenshot({ path: `${out}/${file}-${size.name}.png`, fullPage: true });
    await tab.addScriptTag({ path: axePath }).catch(() => {});
    if (!(await tab.evaluate(() => Boolean(window.axe)))) await tab.evaluate(readFileSync(axePath, "utf8") + ";0"); // the page's security policy blocked it
    const found = await tab.evaluate(() =>
      window.axe.run(document, {
        runOnly: ["wcag2a", "wcag2aa", "wcag21a", "wcag21aa", "wcag22aa"],
        rules: { "target-size": { enabled: true } },
        resultTypes: ["violations", "incomplete"],
      }),
    );
    for (const v of found.violations) say(label, size.name, v.id, `${v.help} [${v.id}] ${v.nodes.length}x, first: ${v.nodes[0].target.join(" ").slice(0, 120)}`, v.nodes.length);
    if (size.name === "desktop" && found.incomplete.length)
      facts.push(`${label}: axe could not decide ${found.incomplete.map((v) => v.id).join(", ")}. Check by hand.`);
    const wide = await sideways(tab);
    if (wide) say(label, size.name, "sideways", `scrolls sideways at ${size.width}px because of ${wide}`);
    for (const x of await suspects(tab)) ask(label, size.name, x);
    if (size.name === "phone") {
      await tab.setViewportSize({ width: 320, height: 740 });
      const narrow = await sideways(tab);
      if (narrow && !wide) say(label, "320px", "sideways", `scrolls sideways because of ${narrow}`);
    }
    if (size.name === "desktop") {
      const dark = await darkContrast(tab, found.violations);
      if (dark) ask(label, "dark theme", dark);
      const hidden = await focus(tab);
      for (const x of hidden) say(label, size.name, "focus", x, hidden.length);
      facts.push(await look(tab, label));
    }
  } catch (e) {
    say(label, size.name, "unchecked", `could not be checked: ${e.message.split("\n")[0].slice(0, 200)}`);
  } finally {
    if (errors.length) say(label, size.name, "script", `script error: ${errors[0].slice(0, 160)}`, errors.length);
    if (logged.length) ask(label, size.name, `the browser console shows an error: ${logged[0].slice(0, 160)}`);
    for (const m of [...missing].slice(0, 5)) say(label, size.name, `missing ${m}`, `${m}, so part of the page is missing`);
    await ctx.close();
  }
}

async function suspects(tab) {
  // each of these is sometimes right, so it is pointed out and never rejected
  return tab.evaluate(() => {
    const out = [];
    const name = (e) => `<${e.tagName.toLowerCase()}${e.id ? "#" + e.id : ""}${e.classList[0] ? "." + e.classList[0] : ""}> "${(e.innerText || "").trim().slice(0, 40)}"`;
    const seen = (e) => e.checkVisibility({ opacityProperty: true, visibilityProperty: true }) && e.getBoundingClientRect().width > 2;
    const all = [...document.body.querySelectorAll("*")].filter(seen);
    const keys = "a[href],button,input,select,textarea,summary,label,[tabindex],[contenteditable]";
    const dead = all.filter(
      (e) => getComputedStyle(e).cursor === "pointer" && getComputedStyle(e.parentElement).cursor !== "pointer" && !e.closest(keys) && !e.querySelector(keys),
    );
    if (dead.length) out.push(`${dead.length}x looks clickable but cannot be reached by keyboard, first: ${name(dead[0])}`);
    const cut = all.find((e) => {
      const words = [...e.childNodes].find((n) => n.nodeType === 3 && n.textContent.trim());
      if (!words) return false;
      const range = document.createRange();
      range.selectNodeContents(words);
      const b = range.getBoundingClientRect();
      for (let p = e; p && p !== document.body; p = p.parentElement) {
        const c = getComputedStyle(p);
        if (/(auto|scroll)/.test(c.overflowX) || c.textOverflow === "ellipsis") return false; // can be reached, or cut on purpose
        const box = p.getBoundingClientRect();
        if (/(hidden|clip)/.test(c.overflowX) && box.width > 2 && b.width > 0) return b.right > box.right + 2 && b.left < innerWidth * 3;
      }
      return false;
    });
    if (cut) out.push(`content is cut off at the side: ${name(cut)}`);
    if (/lorem ipsum|dolor sit amet/i.test(document.body.innerText)) out.push("shows placeholder text (lorem ipsum)");
    const moving = document.getAnimations().find((a) => {
      if (a.playState !== "running" || a.effect.getTiming().iterations !== Infinity) return false;
      return a.effect.getKeyframes().some((k) => ["transform", "translate", "left", "top", "scale", "rotate"].some((x) => x in k));
    });
    if (moving) out.push(`keeps moving although the visitor asked for less motion: ${name(moving.effect.target)}`);
    return out;
  });
}

async function darkContrast(tab, light) {
  // only a page that answers to the system's dark setting can fail here
  const read = () => tab.evaluate(() => window.axe.run(document, { runOnly: ["color-contrast"], resultTypes: ["violations"] }).then((r) => r.violations.flatMap((v) => v.nodes.map((n) => n.target.join(" ")))));
  await tab.emulateMedia({ colorScheme: "dark" });
  await tab.waitForTimeout(400);
  const old = new Set(light.filter((v) => v.id === "color-contrast").flatMap((v) => v.nodes.map((n) => n.target.join(" "))));
  const bad = (await read()).filter((x) => !old.has(x));
  await tab.emulateMedia({ colorScheme: "light" });
  await tab.waitForTimeout(400);
  return bad.length ? `text is too faint in the dark theme ${bad.length}x, first: ${bad[0].slice(0, 120)}` : "";
}

const files = new Set();
const timed = new Set();
for (const entry of cfg.pages) {
  const page = typeof entry === "string" ? { path: entry } : entry;
  const label = page.name || page.path;
  const stem = label.replace(/[^A-Za-z0-9]+/g, "-").replace(/^-|-$/g, "") || "home";
  let file = stem;
  for (let n = 2; files.has(file.toLowerCase()); n++) file = `${stem}-${n}`;
  files.add(file.toLowerCase());
  await Promise.all(SIZES.map((size) => visit(page, label, file, size)));
  if (!timed.has(page.path)) await speed(page, page.path); // steps do not change how a page loads
  timed.add(page.path);
}

async function focus(tab) {
  const bad = new Set();
  await tab.evaluate(() => (document.activeElement && document.activeElement.blur(), window.scrollTo(0, 0)));
  let last = "", same = 0;
  for (let n = 0; n < 60; n++) {
    await tab.keyboard.press("Tab");
    const r = await tab.evaluate(() => {
      const e = document.activeElement;
      if (!e || e === document.body || e.tagName === "IFRAME") return null;
      const style = (x, pseudo) => {
        const c = getComputedStyle(x, pseudo);
        return [c.outlineStyle === "none" ? "" : c.outlineStyle + c.outlineWidth + c.outlineColor, c.boxShadow, c.borderColor, c.borderWidth,
          c.backgroundColor, c.textDecorationLine, c.color, c.opacity, c.transform].join("|");
      };
      const all = () => [style(e), style(e, "::before"), style(e, "::after"), e.parentElement ? style(e.parentElement) : "", e.labels?.[0] ? style(e.labels[0]) : ""].join("~");
      e.style.setProperty("transition", "none", "important");
      const on = all();
      const b = e.getBoundingClientRect();
      const mid = document.elementFromPoint(b.x + b.width / 2, b.y + b.height / 2);
      const inside = b.bottom > 0 && b.top < innerHeight && b.width > 0;
      const covered = inside && mid && !e.contains(mid) && !mid.contains(e) && !e.labels?.[0]?.contains(mid);
      e.blur();
      const off = all();
      e.focus({ preventScroll: true, focusVisible: true });
      e.style.removeProperty("transition");
      if (!e.dataset.uiCheck) e.dataset.uiCheck = String(Math.random());
      const name = (e.getAttribute("aria-label") || e.innerText || e.name || e.id || "").trim().slice(0, 40);
      return { id: e.dataset.uiCheck, what: `<${e.tagName.toLowerCase()}> "${name}"`, plain: on === off, covered };
    });
    if (!r) break;
    if (r.plain) bad.add(`focus cannot be seen on ${r.what}`);
    if (r.covered) bad.add(`something covers ${r.what} when it has focus`);
    same = r.id === last ? same + 1 : 0;
    last = r.id;
    if (same >= 3) {
      bad.add(`keyboard focus is stuck on ${r.what}`);
      break;
    }
  }
  return [...bad].slice(0, 6);
}

async function look(tab, label) {
  // not a judgement: measured facts for the checker to compare with the design brief
  const f = await tab.evaluate(() => {
    const seen = { fonts: {}, sizes: {}, colours: {}, corners: {}, gradients: 0, emoji: 0 };
    const add = (k, v) => (seen[k][v] = (seen[k][v] || 0) + 1);
    for (const e of [document.documentElement, document.body, ...document.body.querySelectorAll("*")]) {
      const b = e.getBoundingClientRect();
      if (!b.width || !b.height) continue;
      const c = getComputedStyle(e);
      if (c.backgroundImage.includes("gradient")) seen.gradients++;
      if (c.backgroundColor !== "rgba(0, 0, 0, 0)" || c.borderTopWidth !== "0px") add("corners", c.borderTopLeftRadius);
      const own = [...e.childNodes].filter((n) => n.nodeType === 3).map((n) => n.textContent).join("").trim();
      if (!own) continue;
      add("fonts", c.fontFamily.split(",")[0].replace(/["']/g, ""));
      add("sizes", c.fontSize);
      add("colours", c.color);
      if (/\p{Extended_Pictographic}/u.test(own)) seen.emoji++;
    }
    return seen;
  });
  const top = (o) => Object.entries(o).sort((a, b) => b[1] - a[1]).slice(0, 6).map(([k]) => k).join(", ") || "none";
  return `${label}: fonts ${top(f.fonts)}; ${Object.keys(f.sizes).length} text sizes; ${Object.keys(f.colours).length} text colours; corners ${top(f.corners)}; ${f.gradients} gradients; ${f.emoji} emoji`;
}

/** Run it with the lock. A lock never stops a check: one whose owner has ended is taken away, and after a minute the
 *  work is done without it and is told so. */
async function alone(work) {
  const end = Date.now() + (cfg.alone ?? 60) * 1000;
  let crowded = false;
  while (!held) {
    try {
      writeFileSync(LOCK, String(process.pid), { flag: "wx" });
      held = true;
    } catch (e) {
      if (e.code !== "EEXIST") break; // nowhere to keep a lock, so measure as if there were none
      let owner = 0;
      try {
        owner = Number(readFileSync(LOCK, "utf8"));
      } catch {}
      if (owner && ended(owner)) rmSync(LOCK, { force: true });
      else if ((crowded = Date.now() > end)) break;
      else await new Promise((r) => setTimeout(r, 100 + Math.random() * 100));
    }
  }
  try {
    return await work(crowded);
  } finally {
    if (held) rmSync(LOCK, { force: true });
    held = false;
  }
}

function speed(page, label) {
  return alone((crowded) => measure(page, label, crowded));
}

async function measure(page, label, crowded) {
  // a mid-range phone on slow 4G. Middle of three runs, because one run is noisy
  const runs = [];
  const from = Date.now();
  for (let n = 0; n < 3; n++) {
    // no isMobile here: with it, Chrome blames early layout jumps on the user and leaves them out
    const ctx = await browser.newContext({ viewport: SIZES[0], hasTouch: true });
    const tab = await ctx.newPage();
    try {
      const cdp = await ctx.newCDPSession(tab);
      await cdp.send("Network.enable");
      await cdp.send("Network.emulateNetworkConditions", { offline: false, latency: 150, downloadThroughput: 204800, uploadThroughput: 93750 });
      await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
      const kinds = {};
      let js = 0;
      cdp.on("Network.responseReceived", (e) => (kinds[e.requestId] = e.type));
      cdp.on("Network.loadingFinished", (e) => (js += kinds[e.requestId] === "Script" ? e.encodedDataLength : 0));
      await tab.addInitScript(() => {
        window.__ui = { lcp: 0, cls: 0, block: 0 };
        const watch = (type, use) => new PerformanceObserver((l) => l.getEntries().forEach(use)).observe({ type, buffered: true });
        watch("largest-contentful-paint", (e) => (window.__ui.lcp = e.startTime));
        watch("layout-shift", (e) => e.hadRecentInput || (window.__ui.cls += e.value));
        watch("longtask", (e) => (window.__ui.block += Math.max(0, e.duration - 50)));
      });
      await tab.goto(base + page.path, { waitUntil: "load", timeout: 60000 });
      await tab.waitForLoadState("networkidle", { timeout: 10000 }).catch(() => {}); // content that arrives late is still the main content
      await tab.waitForTimeout(1000);
      runs.push({ ...(await tab.evaluate(() => window.__ui)), js: js / 1024 });
    } catch {
      // a page that never loads is reported below
    } finally {
      await ctx.close();
    }
  }
  spans.push([from, Date.now()]);
  if (!runs.length) return say(label, "slow phone", "slow", "did not finish loading within 60 seconds");
  const mid = (k) => runs.map((r) => r[k]).sort((a, b) => a - b)[Math.floor(runs.length / 2)];
  const m = { lcp: Math.round(mid("lcp")), cls: +mid("cls").toFixed(3), block: Math.round(mid("block")), js: Math.round(mid("js")) };
  const beside = crowded ? ". Another browser check was measuring speed at the same time, so these may be too high" : "";
  facts.push(`${label}: on a slow phone, main content ${m.lcp} ms, layout shift ${m.cls}, blocked ${m.block} ms, script ${m.js} KB${beside}`);
  const over = (kind, v, max, text) => v > max && say(label, "slow phone", kind, `${text} (limit ${max})`, v);
  over("lcp", m.lcp, budget.lcp_ms, `main content appears after ${m.lcp} ms`);
  over("cls", m.cls, budget.cls, `the layout jumps by ${m.cls}`);
  over("block", m.block, budget.blocking_ms, `scripts block taps for ${m.block} ms`);
  over("js", m.js, budget.js_kb, `ships ${m.js} KB of script`);
}

await browser.close();
writeFileSync(`${out}/report.json`, JSON.stringify({ problems: inOrder(problems), notes: inOrder(notes), facts, timed: spans }, null, 2));
const [wrong, unsure] = [lines(problems), lines(notes)];
console.log(wrong.length ? `${wrong.length} problems:\n- ${wrong.slice(0, 25).join("\n- ")}` : "No problems found.");
if (unsure.length) console.log(`\nLook at these by hand:\n- ${unsure.slice(0, 12).join("\n- ")}`);
console.log(`\nMeasured:\n- ${facts.join("\n- ")}\n\nScreenshots: ${out}`);
process.exit(problems.length ? 1 : 0);
