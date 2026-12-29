// Serves the fixture pages. Usage: node server.mjs <port>
import { readFileSync } from "node:fs";
import { createServer } from "node:http";
const here = new URL(".", import.meta.url);
let speedRuns = 0;
// Good page, but a tab of the speed test hangs for 400 ms. Only the speed test asks for the page without asking for less
// motion. /stalls hangs in the first three such tabs, which is the first measure, and /stalls?always hangs in all.
const STALLS = `<script>
  if (!matchMedia("(prefers-reduced-motion: reduce)").matches)
    fetch("/tick" + location.search).then((r) => r.text()).then((hang) => {
      const end = performance.now() + 400;
      while (hang === "yes" && performance.now() < end);
    });
</script>`;
createServer((q, r) => {
  if (q.url.startsWith("/tick")) return r.writeHead(200).end(++speedRuns <= 3 || q.url.endsWith("?always") ? "yes" : "no");
  if (q.url.startsWith("/stalls")) return r.writeHead(200, { "content-type": "text/html" }).end(readFileSync(new URL("good.html", here), "utf8").replace("</body>", STALLS + "</body>"));
  const f = { "/good": "good.html", "/bad": "bad.html", "/login": "good.html", "/hints": "hints.html", "/broken": "broken.html", "/late": "late.html" }[q.url.split("?")[0]];
  if (q.url === "/") return r.writeHead(200).end("ok");
  if (q.url === "/shift.svg") return setTimeout(() => r.writeHead(200, { "content-type": "image/svg+xml" }).end('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"/>'), 600);
  if (q.url === "/account") return r.writeHead(302, { location: "/login" }).end();
  if (q.url === "/slow") return setTimeout(() => r.writeHead(200).end("Your order is ready. "), 4000);
  if (!f) return r.writeHead(404).end("missing");
  r.writeHead(200, { "content-type": "text/html" }).end(readFileSync(new URL(f, here)));
}).listen(Number(process.argv[2]), "127.0.0.1");
