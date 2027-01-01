import assert from "node:assert/strict";
import { randomUUID } from "node:crypto";
import test from "node:test";
import worker from "./worker.mjs";

const env = { APP_TOKEN: randomUUID(), CURSEFORGE_API_KEY: randomUUID() };
const path = "/fingerprints/432";
const value = 3683828254;
const payload = (n = value) => JSON.stringify({ fingerprints: [n] });
const file = {
  id: 31, modId: 11, gameId: 432, fileFingerprint: value, fileLength: 123,
  hashes: [{ algo: 1, value: "a".repeat(40) }], fileName: "test-1.0.jar"
};
const project = { id: 11, gameId: 432, classId: 6, name: "Example" };

function call(route = path, body, options = {}, bindings = env) {
  const headers = {
    "x-mct-app-token": env.APP_TOKEN, "content-type": "application/json",
    "x-api-key": "ignored", cookie: "ignored", ...options.headers
  };
  return worker.fetch(new Request("https://example.test" + route, {
    method: body == null ? "GET" : "POST", body, ...options, headers
  }), bindings);
}

function stub(t, ...replies) {
  const calls = [];
  t.mock.method(globalThis, "fetch", async (url, config) => {
    calls.push({ url, ...config });
    assert.equal(config.redirect, "error");
    assert.equal(config.headers["x-api-key"], env.CURSEFORGE_API_KEY);
    assert.equal(config.headers["x-mct-app-token"], undefined);
    assert.equal(config.headers.cookie, undefined);
    assert.ok(url.startsWith("https://api.curseforge.com/v1/"));
    const reply = replies.shift();
    if (reply instanceof Error) throw reply;
    assert.ok(reply, "unexpected upstream request");
    return reply instanceof Response ? reply : Response.json({ data: reply });
  });
  return calls;
}

test("token and server configuration required before reading any fingerprint", async t => {
  const calls = stub(t);
  for (const body of [undefined, payload()]) {
    for (const token of ["", randomUUID()]) {
      const result = await call(path, body, { headers: { "x-mct-app-token": token } });
      assert.equal(result.status, 401);
      assert.deepEqual(await result.json(), { error: "unauthorized" });
    }
    for (const bindings of [{}, { APP_TOKEN: env.APP_TOKEN }]) {
      assert.equal((await call(path, body, {}, bindings)).status, 500);
    }
  }
  assert.equal(calls.length, 0);
});

test("discovery is authenticated, uncached and costs no upstream quota", async t => {
  const calls = stub(t);
  const response = await call();
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("cache-control"), "no-store");
  assert.deepEqual(await response.json(), { data: { singleFingerprint: true } });
  assert.equal(calls.length, 0);
});

test("existing GETs retain parameter lists, fixed Minecraft filters and page bounds", async t => {
  const calls = stub(t, [project], [file], []);
  const search = await call("/mods/search?gameId=7&classId=9&pageSize=100&searchFilter=abc&other=x");
  assert.deepEqual(await search.json(), { data: [project] });
  const files = await call("/mods/11/files?pageSize=-3&modLoaderType=4&gameVersion=1.20&searchFilter=x");
  assert.deepEqual(await files.json(), { data: [file] });
  await call("/mods/11/files");
  assert.deepEqual(calls.map(c => c.method), ["GET", "GET", "GET"]);
  assert.deepEqual(calls.map(c => c.url), [
    "https://api.curseforge.com/v1/mods/search?gameId=432&classId=6&searchFilter=abc&pageSize=50",
    "https://api.curseforge.com/v1/mods/11/files?pageSize=1&gameVersion=1.20&modLoaderType=4",
    "https://api.curseforge.com/v1/mods/11/files?pageSize=50"
  ]);
});

test("only one POST route and no direct project lookup", async t => {
  const calls = stub(t);
  for (const route of ["/mods/11", "/mods/abc/files", "/fingerprints/1", "/fingerprints/432/"]) {
    assert.equal((await call(route)).status, 404);
    assert.equal((await call(route, payload())).status, 405);
  }
  for (const route of ["/mods/search", "/mods/11/files"]) {
    assert.equal((await call(route, payload())).status, 405);
    assert.equal((await call(route, undefined, { headers: { "x-mct-app-token": "" } })).status, 401);
  }
  assert.equal((await call(path, payload(), { method: "PUT" })).status, 405);
  assert.equal((await call(path + "?extra=x", payload())).status, 400);
  assert.equal((await call(path + "?extra=x")).status, 400);
  assert.equal(calls.length, 0);
});

test("single uint32 only, including endpoints, without names or paths", async t => {
  const calls = stub(t, { exactMatches: [] }, { exactMatches: [] });
  for (const n of [0, 0xffffffff]) {
    const result = await call(path, "  " + payload(n) + "\n",
                              { headers: { "content-type": "application/json; charset=UTF-8" } });
    assert.deepEqual(await result.json(), { data: { exactMatches: [] } });
    assert.equal(calls.at(-1).body, payload(n));
  }
  for (const bad of ["", "{}", "null", "{", '{"fingerprints":[1,2]}',
                    '{"fingerprints":[1],"name":"x"}', '{"fingerprints":[1],"fingerprints":[2]}',
                    ...[true, -1, 0x100000000, 3.14, "3", null, [1]].map(payload)]) {
    assert.equal((await call(path, bad)).status, 400);
  }
  assert.equal((await call(path, payload(), { headers: { "content-type": "text/plain" } })).status, 415);
  assert.equal(calls.length, 2);
});

test("body size limit includes streamed bodies and mismatched declared sizes", async t => {
  const calls = stub(t);
  assert.equal((await call(path, payload(), { headers: { "content-length": "129" } })).status, 413);
  const body = new ReadableStream({
    start(controller) {
      controller.enqueue(new TextEncoder().encode(payload()));
      controller.enqueue(new Uint8Array(120));
      controller.close();
    }
  });
  assert.equal((await call(path, body, { duplex: "half" })).status, 413);
  assert.equal(calls.length, 0);
});

test("return the exact file and its verified Minecraft mod, never partial matches or extra lists", async t => {
  const calls = stub(t, {
    exactMatches: [{ file: { ...file, downloadUrl: "unused" } }],
    partialMatches: [{ file: { ...file, modId: 88 } }]
  }, { ...project, latestFiles: [file] });
  const response = await call(path, payload());
  assert.equal(response.status, 200);
  assert.equal(response.headers.get("cache-control"), "no-store");
  assert.deepEqual(await response.json(), { data: { exactMatches: [{ file, project }] } });
  assert.deepEqual(calls.map(c => [c.method, c.url, c.body]), [
    ["POST", "https://api.curseforge.com/v1/fingerprints/432", payload()],
    ["GET", "https://api.curseforge.com/v1/mods/11", undefined]
  ]);
});

test("reject wrong game, class, project ID, missing SHA-1 and mismatched fingerprint", async t => {
  const calls = stub(t, { exactMatches: [
    null, {}, ...[{ gameId: 9 }, { fileFingerprint: 12 }, { hashes: [] }, { modId: "../" },
      { modId: 11 }, { modId: 12 }, { modId: 13 }].map(diff => ({ file: { ...file, ...diff } }))
  ] }, { ...project, classId: 12 }, { ...project, id: 12, gameId: 9 }, project);
  assert.deepEqual(await (await call(path, payload())).json(), { data: { exactMatches: [] } });
  assert.equal(calls.length, 4);
});

test("collisions do not allow unbounded upstream work", async t => {
  const files = [11, 11, 12, 13, 14, 15].map(modId => ({ file: { ...file, modId } }));
  const calls = stub(t, { exactMatches: files }, new Response(null, { status: 404 }),
                     { ...project, id: 12 }, { ...project, id: 13 });
  const response = await call(path, payload());
  assert.deepEqual((await response.json()).data.exactMatches.map(x => x.project.id), [12, 13]);
  assert.equal(calls.length, 4);
});

test("quota and upstream failures return small sanitized errors", async t => {
  const secret = env.CURSEFORGE_API_KEY;
  const calls = stub(t, new Response(secret, { status: 429 }), new Error(secret),
                     { exactMatches: [{ file }] }, new Response(secret, { status: 403 }),
                     new Response("bad JSON"), new Response(secret, { status: 503 }));
  for (const status of [429, 502, 502, 502, 503]) {
    const response = status === 503 ? await call("/mods/search") : await call(path, payload());
    assert.equal(response.status, status);
    assert.equal((await response.text()).includes(secret), false);
  }
  assert.equal(calls.length, 6);
});

test("loader-only search accepts a single known loader in the array", async t => {
  const calls = stub(t, []);
  const result = await call("/mods/search?modLoaderTypes=%5B4%5D&sortField=6&sortOrder=desc");
  assert.equal(result.status, 200);
  const query = new URL(calls[0].url).searchParams;
  assert.equal(query.get("modLoaderTypes"), "[4]");
  assert.equal(query.get("sortField"), "6");
  for (const bad of ["[1,4]", "[7]", "0", "[4]&modLoaderType=1"]) {
    assert.equal((await call("/mods/search?modLoaderTypes=" + bad)).status, 400);
  }
  assert.equal(calls.length, 1);
});

test("upstream auth cannot be mistaken for app token rejection", async t => {
  const calls = stub(t, ...[401, 403, 401, 403].map(status => new Response("private", { status })));
  for (const [route, body] of [["/mods/search"], ["/mods/11/files"], [path, payload()], [path, payload()]]) {
    const result = await call(route, body);
    assert.equal(result.status, 502);
    assert.deepEqual(await result.json(), { error: "upstream_auth" });
  }
  assert.equal(calls.length, 4);
});

test("isolate limit resets every minute and separates clients", async t => {
  const calls = stub(t);
  const now = t.mock.method(Date, "now", () => 120000);
  const headers = { "cf-connecting-ip": "192.0.2.1" };
  for (let i = 0; i < 240; i++) {
    assert.equal((await call(path, undefined, { headers })).status, 200);
  }
  assert.equal((await call(path, payload(), { headers })).status, 429);
  assert.equal((await call(path, undefined, { headers: { "cf-connecting-ip": "192.0.2.2" } })).status, 200);
  now.mock.mockImplementation(() => 180000);
  assert.equal((await call(path, undefined, { headers })).status, 200);
  assert.equal(calls.length, 0);
});

test("optional rate limiter runs after authentication and before the upstream call", async t => {
  const calls = stub(t);
  const limit = t.mock.fn(async () => ({ success: false }));
  const bindings = { ...env, RATE_LIMITER: { limit } };
  const headers = { "cf-connecting-ip": "192.0.2.3" };
  const bad = { ...headers, "x-mct-app-token": "bad" };
  assert.equal((await call(path, payload(), { headers: bad }, bindings)).status, 401);
  assert.equal((await call("/mods/search", undefined, { headers }, bindings)).status, 429);
  assert.equal(limit.mock.callCount(), 1);
  assert.deepEqual(limit.mock.calls[0].arguments, [{ key: "192.0.2.3" }]);
  assert.equal(calls.length, 0);
});
