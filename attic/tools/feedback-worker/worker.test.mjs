import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import test from "node:test";

const directory = dirname(fileURLToPath(import.meta.url));
const MAX_BYTES = 8 * 1024 * 1024;

async function loadWorker(file) {
  const source = await readFile(join(directory, file), "utf8");
  const moduleUrl = `data:text/javascript;base64,${Buffer.from(source).toString("base64")}`;
  return (await import(moduleUrl)).default;
}

const worker = await loadWorker("worker.js");
const simpleWorker = await loadWorker("worker-simple.js");

function request({ name = "diag.tar.gz", size = 4, bytes = new Uint8Array([1, 2, 3, 4]), note = "反馈描述", device = "测试设备" } = {}) {
  const file = {
    name,
    size,
    async arrayBuffer() {
      return bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.byteLength);
    },
  };
  const fields = new Map([["file", file], ["note", note], ["device", device]]);
  return { method: "POST", async formData() { return { get: key => fields.get(key) }; } };
}

async function withFetch(mock, run) {
  const originalFetch = globalThis.fetch;
  globalThis.fetch = mock;
  try {
    return await run();
  } finally {
    globalThis.fetch = originalFetch;
  }
}

const privateEnv = { GH_REPO: "private-owner/feedback-box", GH_TOKEN: "test-token" };

test("missing GH_REPO returns configuration failure without calling GitHub", async () => {
  let calls = 0;
  const response = await withFetch(async () => { calls++; }, () => worker.fetch(request(), { GH_TOKEN: "test-token" }));
  assert.equal(response.status, 500);
  assert.match(await response.text(), /missing GH_REPO/);
  assert.equal(calls, 0);
});

test("missing GH_TOKEN returns configuration failure without calling GitHub", async () => {
  let calls = 0;
  const response = await withFetch(async () => { calls++; }, () => worker.fetch(request(), { GH_REPO: "private-owner/feedback-box" }));
  assert.equal(response.status, 500);
  assert.match(await response.text(), /missing GH_TOKEN/);
  assert.equal(calls, 0);
});

test("public source repository is rejected without calling GitHub", async () => {
  let calls = 0;
  const response = await withFetch(async () => { calls++; }, () => worker.fetch(request(), {
    GH_REPO: "1014411313/HyperOS_XJ",
    GH_TOKEN: "test-token",
  }));
  assert.equal(response.status, 500);
  assert.match(await response.text(), /must target a private repository/);
  assert.equal(calls, 0);
});

test("renamed public source repositories are rejected by both workers", async () => {
  for (const repo of ["1014411313/rezhale-toolbox", "xiaomirezhale/rezhale-toolbox"]) {
    for (const target of [worker, simpleWorker]) {
      let calls = 0;
      const response = await withFetch(async () => { calls++; }, () => target.fetch(request(), {
        GH_REPO: repo,
        GH_TOKEN: "test-token",
      }));
      assert.equal(response.status, 500);
      assert.match(await response.text(), /must target a private repository/);
      assert.equal(calls, 0);
    }
  }
});

test("invalid GH_REPO format is rejected before upload", async () => {
  let calls = 0;
  const response = await withFetch(async () => { calls++; }, () => worker.fetch(request(), {
    GH_REPO: "private-owner/feedback-box/extra",
    GH_TOKEN: "test-token",
  }));
  assert.equal(response.status, 500);
  assert.match(await response.text(), /invalid GH_REPO/);
  assert.equal(calls, 0);
});

test("private repository receives the archive and description files", async () => {
  const calls = [];
  const response = await withFetch(async (url, options) => {
    calls.push({ url: String(url), options });
    return new Response("created", { status: 201 });
  }, () => worker.fetch(request(), privateEnv));

  assert.equal(response.status, 200);
  assert.equal(calls.length, 2);
  assert.ok(calls.every(call => call.url.includes("/repos/private-owner/feedback-box/contents/feedback/")));
  assert.ok(calls.every(call => call.options.method === "PUT"));
  assert.ok(calls.every(call => call.options.headers.Authorization === "Bearer test-token"));
  const archive = JSON.parse(calls[0].options.body);
  const description = JSON.parse(calls[1].options.body);
  assert.equal(Buffer.from(archive.content, "base64").toString("hex"), "01020304");
  assert.match(Buffer.from(description.content, "base64").toString("utf8"), /问题描述:\n反馈描述/);
});

test("meta upload failure returns 502 after the archive upload", async () => {
  let calls = 0;
  const response = await withFetch(async () => {
    calls++;
    return calls === 1
      ? new Response("created", { status: 201 })
      : new Response("permission denied", { status: 403 });
  }, () => worker.fetch(request(), privateEnv));

  assert.equal(calls, 2);
  assert.equal(response.status, 502);
  assert.equal(await response.text(), "meta failed: 403 permission denied");
});

test("payloads over 8 MiB are rejected even when MAX_BYTES is configured higher", async () => {
  let calls = 0;
  const response = await withFetch(async () => { calls++; }, () => worker.fetch(
    request({ size: MAX_BYTES + 1 }),
    { ...privateEnv, MAX_BYTES: String(MAX_BYTES * 2) },
  ));
  assert.equal(response.status, 413);
  assert.match(await response.text(), /file too large/);
  assert.equal(calls, 0);
});

test("worker-simple rejects the public source target and malformed repository", async () => {
  let calls = 0;
  for (const GH_REPO of ["1014411313/HyperOS_XJ", "private-owner/feedback-box/extra"]) {
    const response = await withFetch(async () => { calls++; }, () => simpleWorker.fetch(request(), {
      GH_REPO,
      GH_TOKEN: "test-token",
    }));
    assert.equal(response.status, 500);
    assert.match(await response.text(), GH_REPO === "1014411313/HyperOS_XJ"
      ? /must target a private repository/
      : /invalid GH_REPO/);
  }
  assert.equal(calls, 0);
});

test("worker-simple requires an explicit private target and token", async () => {
  let calls = 0;
  const noRepo = await withFetch(async () => { calls++; }, () => simpleWorker.fetch(request(), { GH_TOKEN: "test-token" }));
  assert.equal(noRepo.status, 500);
  assert.match(await noRepo.text(), /missing GH_REPO/);
  const noToken = await withFetch(async () => { calls++; }, () => simpleWorker.fetch(request(), { GH_REPO: privateEnv.GH_REPO }));
  assert.equal(noToken.status, 500);
  assert.match(await noToken.text(), /missing GH_TOKEN/);
  assert.equal(calls, 0);
});

test("worker-simple writes to its configured private target", async () => {
  const calls = [];
  const response = await withFetch(async (url, options) => {
    calls.push({ url: String(url), options });
    return new Response("created", { status: 201 });
  }, () => simpleWorker.fetch(request(), privateEnv));
  assert.equal(response.status, 200);
  assert.equal(calls.length, 2);
  assert.ok(calls.every(call => call.url.includes("/repos/private-owner/feedback-box/contents/feedback/")));
});
