#!/usr/bin/env node
// Opens a project's pages in a real browser and measures what code can measure: accessibility rules, keyboard focus,
// sideways scrolling, load speed and layout jumps, on phone, tablet and desktop. Run by frontend.py, never edited by bots.
// Settings arrive as JSON in UI_CHECK. Playwright and axe-core come from the project being checked.
import { spawn } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { createServer } from "node:net";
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
const out = resolve(cfg.out || ".");
mkdirSync(out, { recursive: true });

let axePath, chromium;
try {
  const need = createRequire(resolve(cfg.modules || ".", "package.json"));
  axePath = need.resolve("axe-core/axe.min.js");
  ({ chromium } = need("playwright"));
} catch {
  console.log(`SETUP: add playwright and axe-core as dev dependencies in ${cfg.modules || "."}, then run: npx playwright install chromium`);
  process.exit(3);
}

const port = await new Promise((ok) => {
  const s = createServer().listen(0, "127.0.0.1", () => {
    const p = s.address().port;
    s.close(() => ok(p));
  });
});
const base = cfg.url || `http://127.0.0.1:${port}`;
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

const browser = await chromium.launch(cfg.browser ? { executablePath: cfg.browser } : {});
const say = (page, size, text) => problems.push(`${page} (${size}): ${text}`);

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

for (const entry of cfg.pages) {
  const page = typeof entry === "string" ? { path: entry } : entry;
  const label = page.name || page.path;
  const file = label.replace(/[^A-Za-z0-9]+/g, "-").replace(/^-|-$/g, "") || "home";
  for (const size of SIZES) {
    const ctx = await browser.newContext({ viewport: size, hasTouch: size.touch, isMobile: size.touch, reducedMotion: "reduce" });
    const tab = await ctx.newPage();
    const errors = [];
    tab.on("pageerror", (e) => errors.push(e.message.split("\n")[0]));
    try {
      const r = await tab.goto(base + page.path, { waitUntil: "load", timeout: 45000 });
      if (!r || r.status() >= 400) {
        say(label, size.name, `answered ${r ? r.status() : "nothing"}`);
        continue;
      }
      await tab.waitForLoadState("networkidle", { timeout: 8000 }).catch(() => {});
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
      for (const v of found.violations) say(label, size.name, `${v.help} [${v.id}] ${v.nodes.length}x, first: ${v.nodes[0].target.join(" ").slice(0, 120)}`);
      if (size.name === "desktop" && found.incomplete.length)
        facts.push(`${label}: axe could not decide ${found.incomplete.map((v) => v.id).join(", ")}. Check by hand.`);
      const wide = await sideways(tab);
      if (wide) say(label, size.name, `scrolls sideways at ${size.width}px because of ${wide}`);
      if (size.name === "phone") {
        await tab.setViewportSize({ width: 320, height: 740 });
        const narrow = await sideways(tab);
        if (narrow && !wide) say(label, "320px", `scrolls sideways because of ${narrow}`);
      }
      if (size.name === "desktop") {
        for (const t of await focus(tab)) say(label, size.name, t);
        facts.push(await look(tab, label));
      }
      if (errors.length) say(label, size.name, `script error: ${errors[0].slice(0, 160)}`);
    } catch (e) {
      say(label, size.name, `could not be checked: ${e.message.split("\n")[0].slice(0, 200)}`);
    } finally {
      await ctx.close();
    }
  }
  await speed(page, label);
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

async function speed(page, label) {
  // a mid-range phone on slow 4G. Middle of three runs, because one run is noisy
  const runs = [];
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
      await tab.waitForTimeout(1500);
      runs.push({ ...(await tab.evaluate(() => window.__ui)), js: js / 1024 });
    } catch {
      // the page's own problem is already reported above
    } finally {
      await ctx.close();
    }
  }
  if (!runs.length) return;
  const mid = (k) => runs.map((r) => r[k]).sort((a, b) => a - b)[Math.floor(runs.length / 2)];
  const m = { lcp: Math.round(mid("lcp")), cls: +mid("cls").toFixed(3), block: Math.round(mid("block")), js: Math.round(mid("js")) };
  facts.push(`${label}: on a slow phone, main content ${m.lcp} ms, layout shift ${m.cls}, blocked ${m.block} ms, script ${m.js} KB`);
  const over = (v, max, text) => v > max && say(label, "slow phone", `${text} (limit ${max})`);
  over(m.lcp, budget.lcp_ms, `main content appears after ${m.lcp} ms`);
  over(m.cls, budget.cls, `the layout jumps by ${m.cls}`);
  over(m.block, budget.blocking_ms, `scripts block taps for ${m.block} ms`);
  over(m.js, budget.js_kb, `ships ${m.js} KB of script`);
}

await browser.close();
writeFileSync(`${out}/report.json`, JSON.stringify({ problems, facts }, null, 2));
console.log(problems.length ? `${problems.length} problems:\n- ${problems.slice(0, 25).join("\n- ")}` : "No problems found.");
console.log(`\nMeasured:\n- ${facts.join("\n- ")}\n\nScreenshots: ${out}`);
process.exit(problems.length ? 1 : 0);
