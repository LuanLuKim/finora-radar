// Frontend server: serves public/ and proxies /api/* to the backend service (same origin, no CORS).
// Run: node src/frontend/server.mjs   Env: FINORA_WEB_PORT=8080  FINORA_BACKEND_URL=http://127.0.0.1:8000
import { createReadStream } from 'node:fs';
import { stat } from 'node:fs/promises';
import http from 'node:http';
import { extname, join, normalize, sep } from 'node:path';
import { fileURLToPath } from 'node:url';

const PUBLIC = fileURLToPath(new URL('./public/', import.meta.url));
const TYPES = {
  '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8', '.svg': 'image/svg+xml', '.png': 'image/png', '.ico': 'image/x-icon',
  '.woff2': 'font/woff2',
};

// Only our own files run in the page. Styles stay inline because the charts set sizes on elements.
// Framing is limited to this machine: the demo recorder frames the product.
const SECURITY = {
  'Content-Security-Policy': "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; "
    + "object-src 'none'; base-uri 'none'; form-action 'self'; frame-ancestors 'self' http://127.0.0.1:*",
  'X-Content-Type-Options': 'nosniff',
  'Referrer-Policy': 'same-origin',
  'Permissions-Policy': 'camera=(), microphone=(), geolocation=()',
};
const MINUTE = 60_000;

// Calls allowed per client in a minute. Sign-in is counted by address, everything else by session.
function limiter({ calls = 1200, signIns = 60 } = {}) {
  const seen = new Map();
  return (req, now = Date.now()) => {
    const signIn = req.method === 'POST' && req.url === '/api/session';
    const session = /(?:^|;\s*)finora_session=([^;]+)/.exec(req.headers.cookie || '')?.[1];
    const key = signIn || !session ? `${signIn}:${req.socket.remoteAddress}` : session;
    let row = seen.get(key);
    if (!row || now >= row.until) {
      if (seen.size >= 10_000) for (const [old, { until }] of seen) if (now >= until) seen.delete(old);
      seen.set(key, row = { count: 0, until: now + MINUTE });
    }
    return ++row.count > (signIn ? signIns : calls) ? Math.ceil((row.until - now) / 1000) : 0;
  };
}

function sendError(res, status, message) {
  res.writeHead(status, { 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify({ error: message }));
}

function proxy(req, res, backend) {
  const target = new URL(req.url, backend);
  const upstream = http.request(target, { method: req.method, headers: { ...req.headers, host: target.host } }, answer => {
    res.writeHead(answer.statusCode, answer.headers);
    answer.pipe(res);
  });
  upstream.on('error', error => sendError(res, 502, `backend unavailable: ${error.code || error.message}`));
  req.pipe(upstream);
}

async function serveStatic(req, res) {
  const path = decodeURIComponent(new URL(req.url, 'http://local').pathname);
  const file = normalize(join(PUBLIC, path.endsWith('/') ? `${path}index.html` : path));
  if (!file.startsWith(PUBLIC.endsWith(sep) ? PUBLIC : PUBLIC + sep)) return sendError(res, 403, 'forbidden');
  try {
    if (!(await stat(file)).isFile()) return sendError(res, 404, 'not found');
  } catch {
    return sendError(res, 404, 'not found');
  }
  res.writeHead(200, { 'Content-Type': TYPES[extname(file)] || 'application/octet-stream', 'Cache-Control': 'no-cache' });
  createReadStream(file).pipe(res);
}

export function createServer({ backend = process.env.FINORA_BACKEND_URL || 'http://127.0.0.1:8000', limits } = {}) {
  const wait = limiter(limits);
  return http.createServer((req, res) => {
    for (const [name, value] of Object.entries(SECURITY)) res.setHeader(name, value);
    if (req.url.startsWith('/api/')) {
      const seconds = wait(req);
      if (!seconds) return proxy(req, res, backend);
      res.setHeader('Retry-After', seconds);
      return sendError(res, 429, 'too_many_requests');
    }
    if (req.method !== 'GET' && req.method !== 'HEAD') return sendError(res, 405, 'method not allowed');
    serveStatic(req, res).catch(error => sendError(res, 500, error.message));
  });
}

if (process.argv[1] && fileURLToPath(import.meta.url) === normalize(process.argv[1])) {
  const port = Number(process.env.FINORA_WEB_PORT || 8080);
  createServer().listen(port, '127.0.0.1', () => console.log(`[frontend] http://127.0.0.1:${port}`));
}
