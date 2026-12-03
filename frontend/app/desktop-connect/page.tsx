"use client";

import {useEffect, useState} from "react";
import {desktopOrigin, hostedOrigin, pairingId} from "../../components/desktop-pairing";

export default function DesktopConnect() {
  const [verified, setVerified] = useState(false);
  const [signedIn, setSignedIn] = useState(false);
  const [connected, setConnected] = useState(false);
  const [working, setWorking] = useState(false);
  const [token, setToken] = useState("");
  const [message, setMessage] = useState("Open this window from Connect Desktop MT5 on the hosted dashboard.");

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

  async function approve() {
    if (!verified || !signedIn || working || !window.opener) return;
    setWorking(true);
    try {
      const response = await fetch("/engine/session/desktop-link", {method: "POST", cache: "no-store"});
      if (!response.ok) throw new Error("Could not approve the desktop link. Check your local sign-in.");
      const grant = await response.json();
      window.opener.postMessage({type: "desktop-approved", challenge: location.hash.slice(1), token: grant.token}, hostedOrigin);
      setConnected(true);
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Could not pair the desktop.");
    } finally {
      setWorking(false);
    }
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
      {verified && signedIn && !connected && <button className="primary" onClick={approve} disabled={working}>Allow demo connection</button>}
      {connected && <p role="status">Approved. You can close this window and finish connecting on the hosted dashboard.</p>}
      {message && <p className="notice" role="status">{message}</p>}
    </div>
  </main>;
}
