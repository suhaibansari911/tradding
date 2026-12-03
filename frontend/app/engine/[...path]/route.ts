import type { NextRequest } from "next/server";

export const runtime = "nodejs";

async function proxy(request: NextRequest, context: {params: Promise<{path: string[]}>}) {
  const origin = process.env.BACKEND_URL ||
    (!process.env.VERCEL ? process.env.GOLD_BACKEND_ORIGIN || "http://127.0.0.1:8870" : undefined);
  if (!origin) {
    return Response.json({detail: "The backend service binding is unavailable"}, {status: 503});
  }

  const {path} = await context.params;
  if (path.some(segment => !/^[a-z0-9-]+$/.test(segment))) {
    return Response.json({detail: "Unknown engine route"}, {status: 404});
  }
  const url = new URL(origin);
  url.pathname = url.pathname.replace(/\/$/, "") + "/api/" + path.join("/");
  url.search = request.nextUrl.search;
  const headers = new Headers();
  for (const key of ["authorization", "cookie", "origin", "content-type", "accept"]) {
    const value = request.headers.get(key);
    if (value !== null) headers.set(key, value);
  }

  try {
    const upstream = await fetch(url, {
      method: request.method,
      headers,
      body: request.method === "GET" ? undefined : await request.arrayBuffer(),
      cache: "no-store",
      redirect: "manual",
      signal: request.signal,
    });
    const responseHeaders = new Headers({"Cache-Control": "no-store"});
    for (const key of ["content-type", "www-authenticate", "retry-after"]) {
      const value = upstream.headers.get(key);
      if (value !== null) responseHeaders.set(key, value);
    }
    for (const cookie of upstream.headers.getSetCookie()) responseHeaders.append("Set-Cookie", cookie);
    return new Response(upstream.body, {status: upstream.status, headers: responseHeaders});
  } catch {
    return Response.json({detail: "The engine service is temporarily unavailable"}, {status: 502});
  }
}

export {proxy as GET, proxy as POST, proxy as PUT};
