// dl.vibe-sellers.com: a caching front for the few upstreams an
// install reads (app/upstream.py). Read-only, this repo and this
// package only. GitHub stays the source of truth: nothing is uploaded
// here, a cache entry simply expires and is fetched again, so a push
// to main or a new release needs no step on Cloudflare.
//
//   /raw/<ref>/<path>         raw.githubusercontent.com/<repo>/<ref>/<path>
//   /api/<endpoint>           api.github.com/repos/<repo>/<endpoint>
//                             (with the GITHUB_TOKEN secret, if set:
//                             5000 req/h for the whole fleet instead
//                             of 60 per user IP)
//   /release/<tag>/<asset>    the R2 copy the release workflow uploads,
//                             else github.com/<repo>/releases/download/
//                             streamed (Range honoured, never cached:
//                             the installer is ~700 MB)
//   /pypi/json, /pypi/<v>/json  pypi.org/pypi/<package>/...
//
// Short links for people (docs, README):
//   /install.sh, /install.ps1   the install scripts on main
//   /VibeSeller-Setup.exe       the latest release's installer
//   /release/latest/<asset>     any asset of the latest release

const REPO = 'zpoint/vibe-seller';
const PACKAGE = 'vibe-seller';
const UA = 'vibe-seller-dl';

const SHA_REF = /^[0-9a-f]{40}\//;
const API_ALLOW = /^(commits|releases|releases\/latest|releases\/tags\/[\w.-]+)$/;
const API_QUERY = new Set(['path', 'per_page', 'sha', 'page']);
const PYPI_ALLOW = /^(json|[\w.+-]+\/json)$/;
const RELEASE_ALLOW = /^[\w.-]+\/[\w.-]+$/;
const SHORT = {
  '/install.sh': '/raw/main/install.sh',
  '/install.ps1': '/raw/main/installer/windows/install.ps1',
  '/VibeSeller-Setup.exe': '/release/latest/VibeSeller-Setup.exe',
};

// Seconds a cached answer is served before the origin is asked again.
const TTL_MOVING = 300; // main, latest release, PyPI
const TTL_API = 120;
const TTL_PINNED = 30 * 24 * 3600; // a commit sha never changes

const PASS_HEADERS = [
  'content-type',
  'content-length',
  'content-range',
  'accept-ranges',
  'etag',
  'last-modified',
  'content-disposition',
];

export default {
  async fetch(request, env, ctx) {
    const url = new URL(request.url);
    if (request.method !== 'GET' && request.method !== 'HEAD') {
      return text(405, 'GET only');
    }
    let path = url.pathname;
    if (path === '/healthz') return text(200, 'ok');
    if (SHORT[path]) path = SHORT[path];

    if (path.startsWith('/raw/')) {
      const rest = path.slice('/raw/'.length);
      if (!rest || rest.includes('..')) return text(404, 'not found');
      const ttl = SHA_REF.test(rest) ? TTL_PINNED : TTL_MOVING;
      return cached(
        request,
        ctx,
        `https://raw.githubusercontent.com/${REPO}/${rest}`,
        ttl,
        {},
      );
    }

    if (path.startsWith('/api/')) {
      const rest = path.slice('/api/'.length);
      if (!API_ALLOW.test(rest)) return text(404, 'not found');
      const query = new URLSearchParams();
      for (const [k, v] of url.searchParams) {
        if (!API_QUERY.has(k)) return text(400, `query ${k} not allowed`);
        query.append(k, v);
      }
      const qs = query.toString();
      const headers = { Accept: 'application/vnd.github+json' };
      if (env.GITHUB_TOKEN) headers.Authorization = `Bearer ${env.GITHUB_TOKEN}`;
      return cached(
        request,
        ctx,
        `https://api.github.com/repos/${REPO}/${rest}${qs ? `?${qs}` : ''}`,
        TTL_API,
        headers,
      );
    }

    if (path.startsWith('/pypi/')) {
      const rest = path.slice('/pypi/'.length);
      if (!PYPI_ALLOW.test(rest)) return text(404, 'not found');
      return cached(
        request,
        ctx,
        `https://pypi.org/pypi/${PACKAGE}/${rest}`,
        TTL_MOVING,
        { Accept: 'application/json' },
      );
    }

    if (path.startsWith('/release/')) {
      let rest = path.slice('/release/'.length);
      if (!RELEASE_ALLOW.test(rest)) return text(404, 'not found');
      if (rest.startsWith('latest/')) {
        const tag = await latestTag(request, env, ctx);
        if (!tag) return text(502, 'latest release unknown');
        rest = `${tag}/${rest.slice('latest/'.length)}`;
      }
      return releaseAsset(
        request,
        env,
        rest,
        `https://github.com/${REPO}/releases/download/${rest}`,
      );
    }

    return text(404, 'not found');
  },
};

// The latest release's tag, from the same cached API answer clients
// read (so a new release shows up here within the API TTL).
async function latestTag(request, env, ctx) {
  const headers = { Accept: 'application/vnd.github+json' };
  if (env.GITHUB_TOKEN) headers.Authorization = `Bearer ${env.GITHUB_TOKEN}`;
  const key = new Request(new URL('/api/releases/latest', request.url), {
    method: 'GET',
  });
  const resp = await cached(
    key,
    ctx,
    `https://api.github.com/repos/${REPO}/releases/latest`,
    TTL_API,
    headers,
  );
  if (resp.status !== 200) return null;
  try {
    return (await resp.json()).tag_name || null;
  } catch {
    return null;
  }
}

function text(status, body) {
  return new Response(body + '\n', {
    status,
    headers: { 'content-type': 'text/plain; charset=utf-8' },
  });
}

function pick(from, extra = {}) {
  const out = new Headers();
  for (const name of PASS_HEADERS) {
    const v = from.get(name);
    if (v !== null) out.set(name, v);
  }
  for (const [k, v] of Object.entries(extra)) out.set(k, v);
  return out;
}

// One shared copy per URL at each edge. The cache key carries no
// conditional header, so every client gets the same entry; the
// client's If-None-Match is answered here from that entry's ETag.
//
// An entry is fresh for `ttl` seconds and kept for STALE_KEEP: once
// stale it is refetched, and if the origin then fails (GitHub rate
// limit, outage) the stale copy is served instead of the error. A
// slightly old manifest is a delay; an error is a failed sync.
const STALE_KEEP = 7 * 24 * 3600;

async function cached(request, ctx, origin, ttl, headers) {
  const cache = caches.default;
  const key = new Request(new URL(request.url).toString(), { method: 'GET' });
  let resp = await cache.match(key);
  let state = 'hit';
  const fetchedAt = Number(resp?.headers.get('x-fetched-at') || 0);
  if (!resp || Date.now() - fetchedAt > ttl * 1000) {
    const upstream = await fetchOrigin(origin, headers);
    if (upstream.status === 200) {
      const body = await upstream.arrayBuffer();
      resp = new Response(body, {
        status: 200,
        headers: pick(upstream.headers, {
          'cache-control': `public, max-age=${STALE_KEEP}`,
          'x-fetched-at': String(Date.now()),
        }),
      });
      resp.headers.delete('content-length');
      ctx.waitUntil(cache.put(key, resp.clone()));
      state = 'miss';
    } else if (resp) {
      state = `stale (origin ${upstream.status})`;
    } else {
      // Nothing to fall back on, and a failure is never cached.
      return new Response(upstream.body, {
        status: upstream.status,
        headers: pick(upstream.headers, { 'x-vibe-upstream': 'error' }),
      });
    }
  }
  const etag = resp.headers.get('etag');
  const inm = request.headers.get('if-none-match');
  const out = pick(resp.headers, {
    'x-vibe-upstream': state,
    'cache-control': 'no-cache',
  });
  if (etag && inm && inm === etag) {
    out.delete('content-length');
    out.delete('content-type');
    return new Response(null, { status: 304, headers: out });
  }
  return new Response(request.method === 'HEAD' ? null : resp.body, {
    status: 200,
    headers: out,
  });
}

async function fetchOrigin(origin, headers) {
  const get = (h) =>
    fetch(origin, { headers: { 'User-Agent': UA, ...h }, redirect: 'follow' })
      .catch(() => new Response('origin unreachable', { status: 502 }));
  const resp = await get(headers);
  if (resp.status === 401 && headers.Authorization) {
    // An expired or revoked token: ask unauthenticated rather than
    // fail every client until someone rotates the secret.
    const { Authorization, ...anon } = headers;
    return get(anon);
  }
  return resp;
}

// A release asset: from the R2 bucket the release workflow uploads to
// (release/<tag>/<asset>), else streamed from GitHub. The fallback
// covers a release from before the bucket existed and an upload that
// failed; either way the client sees the same bytes. Range is honoured
// on both paths so an interrupted installer download resumes.
async function releaseAsset(request, env, rest, origin) {
  if (env.RELEASES) {
    const obj = await env.RELEASES.get(`release/${rest}`, {
      range: request.headers,
    });
    if (obj) {
      const size = obj.size;
      const headers = new Headers({
        'content-type': obj.httpMetadata?.contentType || 'application/octet-stream',
        'accept-ranges': 'bytes',
        etag: obj.httpEtag,
        'x-vibe-upstream': 'r2',
        'cache-control': 'no-store',
        'content-disposition': `attachment; filename="${rest.split('/').pop()}"`,
      });
      if (obj.uploaded) headers.set('last-modified', obj.uploaded.toUTCString());
      const r = obj.range;
      if (request.headers.has('range') && r) {
        const offset = r.offset ?? (r.suffix !== undefined ? size - r.suffix : 0);
        const length = r.length ?? (r.suffix !== undefined ? r.suffix : size - offset);
        headers.set('content-range', `bytes ${offset}-${offset + length - 1}/${size}`);
        headers.set('content-length', String(length));
        return new Response(request.method === 'HEAD' ? null : obj.body, {
          status: 206,
          headers,
        });
      }
      headers.set('content-length', String(size));
      return new Response(request.method === 'HEAD' ? null : obj.body, {
        status: 200,
        headers,
      });
    }
  }
  return stream(request, origin);
}

// Streamed straight through from GitHub, which answers with a redirect
// to its object store; fetch follows it here, so the client only ever
// talks to this host.
async function stream(request, origin) {
  const headers = { 'User-Agent': UA };
  const range = request.headers.get('range');
  if (range) headers.Range = range;
  const upstream = await fetch(origin, {
    method: request.method,
    headers,
    redirect: 'follow',
  });
  return new Response(upstream.body, {
    status: upstream.status,
    headers: pick(upstream.headers, {
      'x-vibe-upstream': 'stream',
      'cache-control': 'no-store',
    }),
  });
}
