// TEMPORARY, removed before this pull request can merge. The speed measure of ui-check.mjs, run by run, on a Mac
// runner while the checker's browser proof is going. It shows what a busy machine does to the "blocked" figure.
import { existsSync } from "node:fs";
import { createRequire } from "node:module";
import { resolve } from "node:path";

const { chromium } = createRequire(resolve(process.env.UI_MODULES, "package.json"))("playwright");
const [url, stop] = process.argv.slice(2);
const start = Date.now();
while (!existsSync(stop)) {
  const browser = await chromium.launch(); // a new browser each time, as each browser check has
  const runs = [];
  for (let n = 0; n < 10; n++) {
    const slowed = n < 7; // the last three run at the machine's own speed, to see what the slowing adds
    const ctx = await browser.newContext({ viewport: { width: 360, height: 740 }, hasTouch: true });
    const tab = await ctx.newPage();
    try {
      const cdp = await ctx.newCDPSession(tab);
      await cdp.send("Network.enable");
      await cdp.send("Network.emulateNetworkConditions", { offline: false, latency: 150, downloadThroughput: 204800, uploadThroughput: 93750 });
      await cdp.send("Emulation.setCPUThrottlingRate", { rate: slowed ? 4 : 1 });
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
      runs.push(`${slowed ? "" : "x1:"}${Math.round(m.block)}[${m.tasks.join(",")}]`);
    } catch (e) {
      runs.push(`error:${e.message.split("\n")[0].slice(0, 60)}`);
    } finally {
      await ctx.close();
    }
  }
  console.log(`at ${Math.round((Date.now() - start) / 1000)} s: ${runs.join(" ")}`);
  await browser.close();
}
