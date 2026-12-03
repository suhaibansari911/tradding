import {createHmac, randomBytes, timingSafeEqual} from "node:crypto";
import {type NextRequest, NextResponse} from "next/server";

export const runtime = "nodejs";
const site = "https://tradding-ashy.vercel.app";
const cookieName = "__Host-gold-desktop-access";
const lifetime = 12 * 3600;
const reply = (detail: string, status: number) =>
  NextResponse.json({detail}, {status, headers: {"Cache-Control": "no-store"}});

function equal(a: string, b: string) {
  const left = Buffer.from(a);
  const right = Buffer.from(b);
  return left.length === right.length && timingSafeEqual(left, right);
}

function sign(value: string, token: string) {
  return createHmac("sha256", token).update("desktop-access:" + value).digest("hex");
}

function configuredToken() {
  const token = process.env.GOLD_CLOUD_OPERATOR_TOKEN?.trim();
  return token && /^[0-9a-f]{64}$/.test(token) ? token : null;
}

export function GET(request: NextRequest) {
  const token = configuredToken();
  if (!token) return reply("Hosted operator sign-in is unavailable.", 503);
  const cookie = request.cookies.get(cookieName)?.value ?? "";
  const [expiry, nonce, signature] = cookie.split(".");
  if (!/^\d{10}$/.test(expiry) || !/^[0-9a-f]{32}$/.test(nonce || "") ||
      !/^[0-9a-f]{64}$/.test(signature || "") || Number(expiry) <= Date.now() / 1000 ||
      !equal(signature, sign(`${expiry}.${nonce}`, token))) return reply("Enter your hosted operator token.", 401);
  return reply("Signed in.", 200);
}

export async function POST(request: NextRequest) {
  if (request.headers.get("origin") !== site) return reply("Use the hosted dashboard to sign in.", 403);
  const token = configuredToken();
  if (!token) return reply("Hosted operator sign-in is unavailable.", 503);
  const body = await request.json().catch(() => null);
  if (typeof body?.token !== "string" || !/^[0-9a-f]{64}$/.test(body.token) || !equal(body.token, token)) {
    return reply("Invalid hosted operator token.", 401);
  }
  const value = `${Math.floor(Date.now() / 1000) + lifetime}.${randomBytes(16).toString("hex")}`;
  const response = reply("Signed in.", 200);
  response.cookies.set(cookieName, `${value}.${sign(value, token)}`, {
    path: "/", httpOnly: true, secure: true, sameSite: "strict", maxAge: lifetime,
  });
  return response;
}

export function DELETE(request: NextRequest) {
  if (request.headers.get("origin") !== site) return reply("Use the hosted dashboard to sign out.", 403);
  const response = reply("Signed out.", 200);
  response.cookies.set(cookieName, "", {path: "/", httpOnly: true, secure: true, sameSite: "strict", maxAge: 0});
  return response;
}
