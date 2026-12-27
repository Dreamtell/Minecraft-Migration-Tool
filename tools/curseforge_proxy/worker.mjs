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

function constantTimeEqual(a, b) {
  if (typeof a !== "string" || typeof b !== "string" || a.length !== b.length) {
    return false;
  }
  let diff = 0;
  for (let i = 0; i < a.length; i++) {
    diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  }
  return diff === 0;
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
  return json(response.status === 429 ? 429 : 502, { error: "upstream_unavailable" });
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
    if (!constantTimeEqual(token, env.APP_TOKEN)) {
      return json(401, { error: "unauthorized" });
    }

    if (!env.CURSEFORGE_API_KEY) {
      return json(500, { error: "server_not_configured" });
    }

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
      if (!response.ok) return json(response.status, { error: "upstream_unavailable" });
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
