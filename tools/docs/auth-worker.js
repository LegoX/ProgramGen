const AUTH_HEADERS = {
  "Cache-Control": "private, no-store, max-age=0",
  "CDN-Cache-Control": "no-store",
  "Vary": "Authorization",
  "X-Robots-Tag": "noindex, noarchive",
};

function reject(request, status = 401) {
  const headers = new Headers(AUTH_HEADERS);
  headers.set("Content-Type", "text/plain; charset=utf-8");
  if (status === 401) {
    headers.set("WWW-Authenticate", 'Basic realm="ProgramGen documentation", charset="UTF-8"');
  }
  const message = status === 401
    ? "Authentication required."
    : "Documentation access is temporarily unavailable.";
  return new Response(request.method === "HEAD" ? null : message, { status, headers });
}

function equalHash(actual, expected) {
  let different = actual.length ^ expected.length;
  for (let index = 0; index < actual.length; index++) {
    different |= actual.charCodeAt(index) ^ expected.charCodeAt(index);
  }
  return different === 0;
}

export default {
  async fetch(request, env) {
    const expected = env.PROGRAMGEN_DOCS_AUTH_SHA256;
    if (typeof expected !== "string" || !/^[a-f0-9]{64}$/.test(expected)) {
      return reject(request, 503);
    }
    const authorization = request.headers.get("Authorization") || "";
    const match = /^Basic\s+([A-Za-z0-9+/]+={0,2})$/i.exec(authorization);
    if (!match) return reject(request);
    try {
      const bytes = Uint8Array.from(atob(match[1]), character => character.charCodeAt(0));
      const digest = await crypto.subtle.digest("SHA-256", bytes);
      const actual = Array.from(new Uint8Array(digest), value => value.toString(16).padStart(2, "0")).join("");
      if (!equalHash(actual, expected)) return reject(request);
    } catch {
      return reject(request);
    }

    const assetRequest = new Request(request);
    assetRequest.headers.delete("Authorization");
    const asset = await env.ASSETS.fetch(assetRequest);
    const response = new Response(asset.body, asset);
    for (const [name, value] of Object.entries(AUTH_HEADERS)) {
      response.headers.set(name, value);
    }
    return response;
  },
};
