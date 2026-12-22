// Serves the fixture pages. Usage: node server.mjs <port>
import { readFileSync } from "node:fs";
import { createServer } from "node:http";
const here = new URL(".", import.meta.url);
createServer((q, r) => {
  const f = { "/good": "good.html", "/bad": "bad.html", "/login": "good.html", "/hints": "hints.html", "/broken": "broken.html", "/late": "late.html" }[q.url.split("?")[0]];
  if (q.url === "/") return r.writeHead(200).end("ok");
  if (q.url === "/shift.svg") return setTimeout(() => r.writeHead(200, { "content-type": "image/svg+xml" }).end('<svg xmlns="http://www.w3.org/2000/svg" width="300" height="400"/>'), 600);
  if (q.url === "/account") return r.writeHead(302, { location: "/login" }).end();
  if (q.url === "/slow") return setTimeout(() => r.writeHead(200).end("Your order is ready. "), 4000);
  if (!f) return r.writeHead(404).end("missing");
  r.writeHead(200, { "content-type": "text/html" }).end(readFileSync(new URL(f, here)));
}).listen(Number(process.argv[2]), "127.0.0.1");
