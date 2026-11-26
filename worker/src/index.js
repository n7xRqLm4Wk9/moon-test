/**
 * Moon external watchdog — runs on Cloudflare's edge, NOT on the phone.
 * This is what catches "Android killed the entire Termux app", which the
 * on-phone watchdog (termux/watchdog.sh) fundamentally can't: it shares
 * fate with the thing it watches, so if Termux dies, so does it.
 *
 * Two jobs, same Worker:
 *  1. POST /register — the phone calls this (via watchdog.sh) whenever
 *     its Quick Tunnel URL changes, so this Worker always knows the
 *     current target even though that URL isn't stable long-term.
 *  2. scheduled() — a cron trigger (every 5 min) that fetches the
 *     registered URL's /health from OUTSIDE your network, and messages
 *     you on Telegram only when the status actually changes (up->down
 *     or down->up), not on every single check.
 *
 * State lives in KV: `target_url` (set by /register) and `last_state`
 * (set by scheduled(), used to detect transitions).
 */

/**
 * Compare two strings without short-circuiting on the first difference.
 * Cloudflare Workers don't expose a stable timingSafeEqual, so do it over
 * fixed-length UTF-8 bytes and always scan the whole (padded) length.
 */
function constantTimeEqual(a, b) {
  const enc = new TextEncoder();
  const aa = enc.encode(a == null ? "" : String(a));
  const bb = enc.encode(b == null ? "" : String(b));
  const len = Math.max(aa.length, bb.length, 1);
  let diff = aa.length ^ bb.length;
  for (let i = 0; i < len; i++) {
    diff |= (aa[i] || 0) ^ (bb[i] || 0);
  }
  return diff === 0;
}

function bearerToken(request) {
  const auth = request.headers.get("Authorization") || "";
  return auth.startsWith("Bearer ") ? auth.slice(7).trim() : "";
}

function authorized(env, request) {
  // Fail closed: no configured secret means nobody may use the protected
  // endpoints, and "Bearer undefined" must never be a valid credential.
  return Boolean(env.REGISTER_SECRET) && constantTimeEqual(
    bearerToken(request), env.REGISTER_SECRET
  );
}

function jsonResponse(payload, status = 200) {
  return new Response(JSON.stringify(payload), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

function validTunnelUrl(value, env) {
  let parsed;
  try {
    parsed = new URL(value);
  } catch {
    return false;
  }
  if (parsed.protocol !== "https:" || parsed.username || parsed.password) return false;
  if (parsed.port && parsed.port !== "443") return false;

  const configured = (env.ALLOWED_TUNNEL_HOSTS || "trycloudflare.com")
    .split(",")
    .map((h) => h.trim().toLowerCase().replace(/^\./, ""))
    .filter(Boolean);
  const host = parsed.hostname.toLowerCase().replace(/\.$/, "");
  return configured.some((suffix) => host === suffix || host.endsWith("." + suffix));
}

async function sendTelegram(env, text) {
  const url = `https://api.telegram.org/bot${env.TELEGRAM_BOT_TOKEN}/sendMessage`;
  const resp = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      chat_id: env.TELEGRAM_CHAT_ID,
      text,
      disable_notification: false,
    }),
  });
  if (!resp.ok) {
    // Don't throw — a failed notification shouldn't crash the cron run
    // or block state from being saved. Logged for `wrangler tail`.
    console.error("Telegram send failed:", resp.status, await resp.text());
  }
}

async function checkHealth(targetUrl) {
  try {
    const resp = await fetch(`${targetUrl.replace(/\/$/, "")}/health`, {
      signal: AbortSignal.timeout(8000),
    });
    return resp.ok;
  } catch {
    return false; // timeout, DNS failure, connection refused, etc. — all "down"
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);

    if (url.pathname === "/register" && request.method === "POST") {
      if (!env.REGISTER_SECRET) {
        return jsonResponse({ error: "server misconfigured: no REGISTER_SECRET" }, 503);
      }
      if (!authorized(env, request)) {
        return jsonResponse({ error: "unauthorized" }, 401);
      }

      let body;
      try {
        body = await request.json();
      } catch {
        return jsonResponse({ error: "invalid JSON" }, 400);
      }

      const targetUrl = typeof body.url === "string" ? body.url.trim() : "";
      if (!validTunnelUrl(targetUrl, env)) {
        return jsonResponse({
          error: "url must be https on an allowed trycloudflare/tunnel host",
        }, 400);
      }

      const previous = await env.MOON_WATCHDOG_KV.get("target_url");
      await env.MOON_WATCHDOG_KV.put("target_url", targetUrl);

      if (previous !== targetUrl) {
        // A URL change means the tunnel restarted — treat it as an
        // unknown state rather than assuming "still up", so the very
        // next scheduled check re-establishes ground truth cleanly
        // instead of possibly suppressing a real down->down non-event.
        await env.MOON_WATCHDOG_KV.delete("last_state");
      }

      return jsonResponse({ ok: true, registered: targetUrl });
    }

    if (url.pathname === "/status") {
      // The URL is a live endpoint for Moon; don't hand it to strangers.
      if (!authorized(env, request)) {
        return jsonResponse({ error: "unauthorized" }, 401);
      }
      const targetUrl = await env.MOON_WATCHDOG_KV.get("target_url");
      const lastState = await env.MOON_WATCHDOG_KV.get("last_state");
      return jsonResponse({ target_url: targetUrl, last_state: lastState });
    }

    return new Response("moon watchdog worker — see /status", { status: 200 });
  },

  async scheduled(controller, env, ctx) {
    const targetUrl = await env.MOON_WATCHDOG_KV.get("target_url");
    if (!targetUrl) {
      console.log("no target_url registered yet — nothing to check");
      return;
    }

    const isUp = await checkHealth(targetUrl);
    const currentState = isUp ? "up" : "down";
    const previousState = await env.MOON_WATCHDOG_KV.get("last_state");

    if (currentState !== previousState) {
      const now = new Date().toISOString().replace("T", " ").slice(0, 16) + " UTC";
      if (currentState === "down") {
        await sendTelegram(env, `⚠️ Moon is unreachable (external check) as of ${now}\n${targetUrl}`);
      } else if (previousState === "down") {
        // Only announce recovery if we'd previously confirmed it was
        // down — not on the very first check ever (previousState null).
        await sendTelegram(env, `✅ Moon is back up as of ${now}`);
      }
    }

    await env.MOON_WATCHDOG_KV.put("last_state", currentState);
  },
};
