"use client";

import {useEffect, useRef, useState} from "react";
import {desktopOrigin, hostedOrigin, pairingId} from "../../components/desktop-pairing";

function allowed(path: string, method: string) {
  if (method === "GET") return path === "dashboard";
  if (method === "PUT") return path === "settings";
  return method === "POST" && (
    ["backtest", "control/start", "control/stop", "control/emergency-stop"].includes(path) ||
    /^positions\/[0-9]{1,20}\/close$/.test(path)
  );
}

export default function DesktopConnect() {
  const [verified, setVerified] = useState(false);
  const [signedIn, setSignedIn] = useState(false);
  const [connected, setConnected] = useState(false);
  const [working, setWorking] = useState(false);
  const [token, setToken] = useState("");
  const [message, setMessage] = useState("Open this window from Connect Desktop MT5 on the hosted dashboard.");
  const port = useRef<MessagePort | null>(null);

  useEffect(() => {
    const opener = window.opener;
    const challenge = location.hash.slice(1);
    if (location.origin !== desktopOrigin || !opener || !pairingId.test(challenge)) return;
    let active = true;
    function receive(event: MessageEvent) {
      if (event.origin !== hostedOrigin || event.source !== opener ||
          event.data?.type !== "host-verified" || event.data.challenge !== challenge) return;
      setVerified(true);
      setMessage("");
      void fetch("/engine/session", {cache: "no-store"}).then(response => {
        if (active && response.ok) setSignedIn(true);
      }).catch(() => {
        if (active) setMessage("The local trading engine is unavailable.");
      });
    }
    window.addEventListener("message", receive);
    opener.postMessage({type: "desktop-ready", challenge}, hostedOrigin);
    return () => {
      active = false;
      window.removeEventListener("message", receive);
      port.current?.close();
    };
  }, []);

  async function signIn(event: React.FormEvent) {
    event.preventDefault();
    if (!verified || working) return;
    setWorking(true);
    setMessage("");
    try {
      const response = await fetch("/engine/session", {method: "POST", headers: {Authorization: "Bearer " + token}});
      if (!response.ok) throw new Error(response.status === 401 ? "The local operator token is invalid." :
        "Could not sign in to the local engine.");
      setToken("");
      setSignedIn(true);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not sign in to the local engine.");
    } finally {
      setWorking(false);
    }
  }

  function approve() {
    if (!verified || !signedIn || port.current || !window.opener) return;
    const channel = new MessageChannel();
    port.current = channel.port1;
    channel.port1.onmessage = async ({data}) => {
      if (!data || typeof data.id !== "string" || !pairingId.test(data.id) ||
          typeof data.path !== "string" || !allowed(data.path, data.method)) return;
      const body = data.body;
      if (body != null && (typeof body !== "string" || body.length > 2_000_000 || data.method === "GET")) return;
      try {
        const response = await fetch("/engine/" + data.path, {
          method: data.method, body, headers: {"Content-Type":"application/json"},
          cache: "no-store", redirect: "error",
        });
        const payload = await response.json();
        channel.port1.postMessage({id: data.id, status: response.status, body: payload});
      } catch {
        channel.port1.postMessage({id: data.id, status: 502, body: {detail: "The local trading engine is unavailable."}});
      }
    };
    window.opener.postMessage({type: "desktop-connected", challenge: location.hash.slice(1)}, hostedOrigin, [channel.port2]);
    setConnected(true);
  }

  return <main className="frame">
    <div className="signin">
      <h1>Connect Desktop MT5</h1>
      {verified && <p className="muted">{hostedOrigin} is requesting access to prices, positions and demo trade controls on this PC.</p>}
      {verified && !signedIn && <form onSubmit={signIn}>
        <label>Local operator token<input type="password" value={token} required
          onChange={event => setToken(event.target.value)}/></label>
        <button className="primary" disabled={working}>Sign in locally</button>
      </form>}
      {verified && signedIn && !connected && <button className="primary" onClick={approve}>Allow demo connection</button>}
      {connected && <><p role="status">Connected. Keep this window open while using the hosted dashboard.</p>
        <button onClick={() => window.close()}>Disconnect desktop</button></>}
      {message && <p className="notice" role="status">{message}</p>}
    </div>
  </main>;
}
