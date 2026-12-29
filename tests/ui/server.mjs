// Serves the fixture pages. Usage: node server.mjs <port>
import { readFileSync } from "node:fs";
import { createServer } from "node:http";
const here = new URL(".", import.meta.url);
let speedRuns = 0;
// A good page, but for a tab of the speed test. Only the speed test asks for the page without asking for less motion,
// and a measure is three such tabs. In them the page hangs for 400 ms, or its main content arrives late:
//   /stalls          hangs in the first measure only
//   /stalls?always   hangs in every measure
//   /stalls?swap     is late in the first measure and hangs from the second on
//   /stalls?gone     hangs in the first measure and does not answer after it
//   /stalls?wait&always   hangs in every measure and takes 6 seconds to answer
const STALLS = `<script>
  if (!matchMedia("(prefers-reduced-motion: reduce)").matches) {
    // room for the late content from the start, so that nothing jumps when it arrives
    document.querySelector("h1").insertAdjacentHTML("afterend", '<p id="late" style="height: 320px; overflow: hidden; font-size: 2rem"></p>');
    fetch("/tick" + location.search).then((r) => r.text()).then(async (what) => {
      if (what === "late") document.getElementById("late").textContent = (await (await fetch("/slow")).text()).repeat(20);
      const end = performance.now() + 400;
      while (what === "hang" && performance.now() < end);
    });
  }
</script>`;
const tick = (url) => {
  const first = ++speedRuns <= 3;
  if (url.endsWith("?swap")) return first ? "late" : "hang";
  return first || url.endsWith("always") ? "hang" : "no";
};
const stalls = (q, r) => {
  if (q.url.endsWith("?gone") && speedRuns >= 3) return q.socket.destroy();
  const page = readFileSync(new URL("good.html", here), "utf8").replace("</body>", STALLS + "</body>");
  setTimeout(() => r.writeHead(200, { "content-type": "text/html" }).end(page), q.url.includes("?wait") ? 6000 : 0);
};
createServer((q, r) => {
  if (q.url.startsWith("/tick")) return r.writeHead(200).end(tick(q.url));
  if (q.url.startsWith("/stalls")) return stalls(q, r);
  const f = { "/good": "good.html", "/bad": "bad.html", "/login": "good.html", "/hints": "hints.html", "/broken": "broken.html", "/late": "late.html" }[q.url.split("?")[0]];
  if (q.url === "/") return r.writeHead(200).end("ok");
  if (q.url === "/shift.svg") return setTimeout(() => r.writeHead(200, { "content-type": "image/svg+xml" }).end('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"/>'), 600);
  if (q.url === "/account") return r.writeHead(302, { location: "/login" }).end();
  if (q.url === "/slow") return setTimeout(() => r.writeHead(200).end("Your order is ready. "), 4000);
  if (!f) return r.writeHead(404).end("missing");
  r.writeHead(200, { "content-type": "text/html" }).end(readFileSync(new URL(f, here)));
}).listen(Number(process.argv[2]), "127.0.0.1");
