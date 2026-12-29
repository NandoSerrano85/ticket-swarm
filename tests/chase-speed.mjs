// TEMPORARY, removed before this pull request can merge. The speed measure of ui-check.mjs, run by run, on a Mac
// runner while the checker's browser proof is going. Like a real check it measures three times with the lock that
// keeps speed tests apart, then lets go. It shows what is left of the "blocked" figure on a busy machine.
import { existsSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { createRequire } from "node:module";
import { tmpdir } from "node:os";
import { resolve } from "node:path";

const { chromium } = createRequire(resolve(process.env.UI_MODULES, "package.json"))("playwright");
const [url, stop] = process.argv.slice(2);
const LOCK = resolve(tmpdir(), `ticket-swarm-speed-${process.getuid()}.lock`);
const start = Date.now();
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
while (!existsSync(stop)) {
  const asked = Date.now();
  for (;;) {
    try {
      writeFileSync(LOCK, String(process.pid), { flag: "wx" });
      break;
    } catch {
      await wait(100 + Math.random() * 100);
    }
  }
  const waited = Date.now() - asked;
  const browser = await chromium.launch(); // a new browser each time, as each browser check has
  const runs = [];
  for (let n = 0; n < 3; n++) {
    const ctx = await browser.newContext({ viewport: { width: 360, height: 740 }, hasTouch: true });
    const tab = await ctx.newPage();
    try {
      const cdp = await ctx.newCDPSession(tab);
      await cdp.send("Network.enable");
      await cdp.send("Network.emulateNetworkConditions", { offline: false, latency: 150, downloadThroughput: 204800, uploadThroughput: 93750 });
      await cdp.send("Emulation.setCPUThrottlingRate", { rate: 4 });
      await tab.addInitScript(() => {
        window.__ui = { block: 0, tasks: [] };
        new PerformanceObserver((l) =>
          l.getEntries().forEach((e) => {
            window.__ui.block += Math.max(0, e.duration - 50);
            window.__ui.tasks.push(`${Math.round(e.duration)}@${Math.round(e.startTime)}`);
          }),
        ).observe({ type: "longtask", buffered: true });
      });
      await tab.goto(url, { waitUntil: "load", timeout: 60000 });
      await tab.waitForLoadState("networkidle", { timeout: 10000 }).catch(() => {});
      await tab.waitForTimeout(1000);
      const m = await tab.evaluate(() => window.__ui);
      runs.push(`${Math.round(m.block)}[${m.tasks.join(",")}]`);
    } catch (e) {
      runs.push(`error:${e.message.split("\n")[0].slice(0, 60)}`);
    } finally {
      await ctx.close();
    }
  }
  await browser.close();
  rmSync(LOCK, { force: true });
  console.log(`at ${Math.round((Date.now() - start) / 1000)} s: ${runs.join(" ")} (waited ${waited} ms)`);
  await wait(1500);
}
