const UPSTREAM = "https://api.curseforge.com/v1";

function json(status, obj) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: {
      "content-type": "application/json; charset=utf-8",
      "cache-control": "no-store"
    }
  });
}

// Keep the application key on this Worker. Never log tokens or client addresses.
async function constantTimeEqual(a, b) {
  const digest = text => crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
  const [left, right] = await Promise.all([digest(a), digest(b)]);
  if (crypto.subtle.timingSafeEqual) return crypto.subtle.timingSafeEqual(left, right);
  // Standard Web Crypto runtimes without the Workers extension.
  const x = new Uint8Array(left);
  const y = new Uint8Array(right);
  let diff = 0;
  for (let i = 0; i < x.length; i++) diff |= x[i] ^ y[i];
  return diff === 0;
}

// Use a Cloudflare rate limit binding if configured. Otherwise this guard only
// covers one isolate. Reset together each minute and bound transient addresses.
const counts = new Map();
let minute = -1;

async function limited(request, env) {
  const ip = request.headers.get("cf-connecting-ip");
  if (!ip) return false;
  if (env.RATE_LIMITER) {
    const result = await env.RATE_LIMITER.limit({ key: ip });
    return !result.success;
  }
  const now = Math.floor(Date.now() / 60000);
  if (now !== minute) {
    counts.clear();
    minute = now;
  }
  if (counts.size >= 2048 && !counts.has(ip)) counts.delete(counts.keys().next().value);
  const count = (counts.get(ip) || 0) + 1;
  counts.set(ip, count);
  return count > 240;
}

function cleanParams(url, allowed, fixed = {}) {
  const out = new URLSearchParams();

  for (const [key, value] of Object.entries(fixed)) {
    out.set(key, value);
  }

  for (const key of allowed) {
    if (Object.prototype.hasOwnProperty.call(fixed, key)) continue;
    const value = url.searchParams.get(key);
    if (value !== null && value !== "") {
      out.set(key, value);
    }
  }

  const pageSize = out.get("pageSize");
  if (pageSize) {
    const n = parseInt(pageSize, 10);
    out.set(
      "pageSize",
      String(Number.isFinite(n) ? Math.min(Math.max(n, 1), 50) : 50)
    );
  }

  return out;
}

const FINGERPRINT_PATH = "/fingerprints/432";
const MAX_BODY = 128;

function upstream(env, path, body) {
  const headers = {
    "x-api-key": env.CURSEFORGE_API_KEY,
    "accept": "application/json",
    "user-agent": "MinecraftMigrationTool-Worker/1.0"
  };
  if (body) headers["content-type"] = "application/json";
  return fetch(UPSTREAM + path, {
    method: body ? "POST" : "GET",
    headers, body, redirect: "error"
  });
}

function failure(response) {
  if (response.status === 401 || response.status === 403) {
    return json(502, { error: "upstream_auth" });
  }
  const status = response.status >= 400 && response.status <= 599 ? response.status : 502;
  return json(status, { error: "upstream_unavailable" });
}

async function fingerprint(request, env) {
  // Older proxies reject this GET. Do not spend upstream quota on discovery.
  if (request.method === "GET") return json(200, { data: { singleFingerprint: true } });
  const type = request.headers.get("content-type") || "";
  if (type.split(";")[0].trim().toLowerCase() !== "application/json") {
    return json(415, { error: "json_required" });
  }
  if (Number(request.headers.get("content-length")) > MAX_BODY) {
    return json(413, { error: "body_too_large" });
  }
  const bytes = new Uint8Array(MAX_BODY);
  let size = 0;
  for await (const chunk of request.body || []) {
    if (size + chunk.length > MAX_BODY) return json(413, { error: "body_too_large" });
    bytes.set(chunk, size);
    size += chunk.length;
  }
  // Only one unsigned integer. Reject duplicate keys and extra fields.
  const text = new TextDecoder().decode(bytes.subarray(0, size));
  const match = /^\s*\{\s*"fingerprints"\s*:\s*\[\s*(0|[1-9]\d{0,9})\s*\]\s*\}\s*$/.exec(text);
  if (!match || Number(match[1]) > 0xffffffff) {
    return json(400, { error: "invalid_fingerprint" });
  }
  const value = Number(match[1]);
  const response = await upstream(env, FINGERPRINT_PATH, JSON.stringify({ fingerprints: [value] }));
  if (!response.ok) return failure(response);
  const matches = (await response.json()).data?.exactMatches;
  if (!Array.isArray(matches)) return json(502, { error: "invalid_response" });

  // Resolve only IDs returned by CurseForge. Bound lookups even on collisions.
  const projects = new Map();
  const exactMatches = [];
  for (const item of matches) {
    const file = item?.file;
    const id = file?.modId;
    if (!Number.isSafeInteger(id) || id <= 0 || file.fileFingerprint !== value ||
        file.gameId !== 432 || !Number.isSafeInteger(file.fileLength) ||
        !file.hashes?.some(h => h.algo === 1)) continue;
    if (!projects.has(id)) {
      if (projects.size >= 3) continue;
      const result = await upstream(env, "/mods/" + id);
      if (!result.ok && result.status !== 404) return failure(result);
      projects.set(id, result.ok ? (await result.json()).data : null);
    }
    const project = projects.get(id);
    if (project?.id !== id || project.gameId !== 432 || project.classId !== 6) continue;
    const { fileFingerprint, fileLength, hashes, fileName, displayName, gameVersions } = file;
    const { name, slug, authors, summary, downloadCount, links, categories, logo } = project;
    exactMatches.push({
      file: { id: file.id, modId: id, gameId: 432, fileFingerprint, fileLength,
              hashes, fileName, displayName, gameVersions },
      project: { id, gameId: 432, classId: 6, name, slug, authors, summary,
                 downloadCount, links, categories, logo }
    });
  }
  return json(200, { data: { exactMatches } });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const isFingerprint = url.pathname === FINGERPRINT_PATH;

    if (request.method !== "GET" && !(isFingerprint && request.method === "POST")) {
      return json(405, { error: "method_not_allowed" });
    }

    if (!env.APP_TOKEN) {
      return json(500, { error: "server_not_configured" });
    }

    const token = request.headers.get("x-mct-app-token") || "";
    if (!token || !(await constantTimeEqual(token, env.APP_TOKEN))) {
      return json(401, { error: "unauthorized" });
    }

    if (!env.CURSEFORGE_API_KEY) {
      return json(500, { error: "server_not_configured" });
    }

    if (await limited(request, env)) return json(429, { error: "rate_limited" });

    if (isFingerprint) {
      if (url.search) return json(400, { error: "unexpected_parameters" });
      try {
        return await fingerprint(request, env);
      } catch {
        return json(502, { error: "upstream_unavailable" });
      }
    }

    let path;
    let params;

    if (url.pathname === "/mods/search") {
      path = "/mods/search";
      params = cleanParams(
        url,
        [
          "searchFilter",
          "pageSize",
          "sortField",
          "sortOrder",
          "gameVersion",
          "modLoaderType"
        ],
        {
          gameId: "432",
          classId: "6"
        }
      );
      const loaders = url.searchParams.get("modLoaderTypes");
      if (loaders !== null) {
        if (!/^\[[1456]\]$/.test(loaders) || params.has("modLoaderType")) {
          return json(400, { error: "invalid_loader" });
        }
        params.set("modLoaderTypes", loaders);
      }
    } else {
      const match = url.pathname.match(/^\/mods\/(\d+)\/files$/);
      if (!match) {
        return json(404, { error: "not_found" });
      }

      path = "/mods/" + match[1] + "/files";
      params = cleanParams(url, [
        "pageSize",
        "gameVersion",
        "modLoaderType"
      ]);
    }

    if (!params.get("pageSize")) {
      params.set("pageSize", "50");
    }

    try {
      const response = await upstream(env, path + "?" + params.toString());
      if (!response.ok) return failure(response);
      return new Response(response.body, {
        status: response.status,
        headers: {
          "content-type":
            response.headers.get("content-type") ||
            "application/json; charset=utf-8",
          "cache-control": "no-store"
        }
      });
    } catch {
      return json(502, { error: "upstream_unavailable" });
    }
  }
};
