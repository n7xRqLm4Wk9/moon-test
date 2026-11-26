"""Worker auth/host checks, run through node (skipped if node is absent)."""
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

JS = r'''
import assert from "node:assert/strict";
import { pathToFileURL } from "node:url";
const { default: worker } = await import(pathToFileURL(process.argv[1]).href);

function env(secret = "s3cret", hosts = "trycloudflare.com") {
  const store = new Map();
  return {
    REGISTER_SECRET: secret,
    ALLOWED_TUNNEL_HOSTS: hosts,
    TELEGRAM_BOT_TOKEN: "bot",
    TELEGRAM_CHAT_ID: "chat",
    MOON_WATCHDOG_KV: {
      get: async (k) => (store.has(k) ? store.get(k) : null),
      put: async (k, v) => store.set(k, v),
      delete: async (k) => store.delete(k),
    },
    store,
  };
}

function req(path, method = "GET", token = null, body = null) {
  const headers = {};
  if (token !== null) headers.Authorization = "Bearer " + token;
  return new Request("https://watchdog.example" + path, {
    method,
    headers,
    body: body === null ? undefined : JSON.stringify(body),
  });
}

// /status is authenticated and doesn't leak the tunnel URL to strangers.
let e = env();
await e.MOON_WATCHDOG_KV.put("target_url", "https://abc.trycloudflare.com");
let r = await worker.fetch(req("/status"), e);
assert.equal(r.status, 401);
assert.ok(!(await r.text()).includes("trycloudflare"));
r = await worker.fetch(req("/status", "GET", "s3cre"), e);
assert.equal(r.status, 401);
r = await worker.fetch(req("/status", "GET", "s3cret"), e);
assert.equal(r.status, 200);
assert.ok((await r.text()).includes("trycloudflare"));

// Missing secret fails closed — "Bearer undefined" must not authenticate.
e = env("");
r = await worker.fetch(req("/status", "GET", "undefined"), e);
assert.equal(r.status, 401);
r = await worker.fetch(req("/register", "POST", "undefined",
                           { url: "https://abc.trycloudflare.com" }), e);
assert.equal(r.status, 503);

// Wrong secret (even one character off) is rejected.
e = env();
r = await worker.fetch(req("/register", "POST", "s3cre",
                           { url: "https://abc.trycloudflare.com" }), e);
assert.equal(r.status, 401);

// Only https URLs on expected hosts are registered.
for (const bad of ["http://abc.trycloudflare.com",
                   "https://evil.example.com",
                   "https://abc.trycloudflare.com.evil.example.com",
                   "not a url"]) {
  const r = await worker.fetch(req("/register", "POST", "s3cret", { url: bad }), e);
  assert.equal(r.status, 400, "accepted " + bad);
}
r = await worker.fetch(req("/register", "POST", "s3cret",
                           { url: "https://abc.trycloudflare.com" }), e);
assert.equal(r.status, 200);
assert.equal(e.store.get("target_url"), "https://abc.trycloudflare.com");

// A named tunnel host can be added explicitly via a plain binding.
r = await worker.fetch(req("/register", "POST", "s3cret",
                           { url: "https://moon.example.com" }),
                       env("s3cret", "example.com"));
assert.equal(r.status, 200);
console.log("worker checks passed");
'''


@unittest.skipUnless(shutil.which("node"), "node is not installed")
class TestWorkerSecurity(unittest.TestCase):
    def test_auth_and_url_validation(self):
        with tempfile.TemporaryDirectory() as d:
            mjs = os.path.join(d, "worker.mjs")
            shutil.copyfile(ROOT / "worker" / "src" / "index.js", mjs)
            proc = subprocess.run(
                ["node", "--input-type=module", "-e", JS, mjs],
                capture_output=True, text=True, timeout=30,
            )
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        self.assertIn("worker checks passed", proc.stdout)


if __name__ == "__main__":
    unittest.main()
