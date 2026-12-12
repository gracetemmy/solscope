// Some networks cannot reach api.vercel.com, while vercel.com/api serves the same API. The Vercel CLI only accepts an API
// address without a path, so this localhost-only forwarder adds the /api prefix. Used by scripts/publish_site.py.
import http from "http";
import https from "https";

http.createServer((req, res) => {
  const up = https.request({ host: "vercel.com", path: "/api" + req.url, method: req.method,
    headers: { ...req.headers, host: "vercel.com" } }, (r) => { res.writeHead(r.statusCode, r.headers); r.pipe(res); });
  up.on("error", () => { if (!res.headersSent) res.writeHead(502); res.end(); });
  req.pipe(up);
}).listen(8099, "127.0.0.1");
