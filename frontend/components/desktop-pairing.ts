"use client";

import {useCallback, useEffect, useRef, useState} from "react";

export const desktopOrigin = "http://127.0.0.1:3030";
export const hostedOrigin = "https://tradding-ashy.vercel.app";
export const pairingId = /^[0-9a-f-]{36}$/;
const localEngine = "http://127.0.0.1:8870";
const storageKey = "gold-desktop-link";
const capabilityPattern = /^[A-Za-z0-9_-]{43}$/;

function desktopFetch(capability: string, path: string, init: RequestInit = {}) {
  const headers = new Headers(init.headers);
  headers.set("Authorization", `Desktop ${capability}`);
  if (init.body != null) headers.set("Content-Type", "application/json");
  const options: RequestInit & {targetAddressSpace: "loopback"} = {
    ...init, headers, cache: "no-store", credentials: "omit", redirect: "error", targetAddressSpace: "loopback",
  };
  return fetch(`${localEngine}/api/${path}`, options);
}

export function useDesktopPairing() {
  const popup = useRef<Window | null>(null);
  const challenge = useRef("");
  const capability = useRef("");
  const [connected, setConnected] = useState(false);
  const [approved, setApproved] = useState(false);
  const [status, setStatus] = useState("");

  const disconnect = useCallback((message = "") => {
    popup.current?.close();
    popup.current = null;
    if (capability.current) {
      void desktopFetch(capability.current, "session/desktop-link", {method: "DELETE"}).catch(() => {});
    }
    capability.current = "";
    sessionStorage.removeItem(storageKey);
    setConnected(false);
    setApproved(false);
    setStatus(message);
  }, []);

  const finish = useCallback(async () => {
    const granted = capability.current;
    if (!granted) return;
    setStatus("Connecting to the local trading engine…");
    try {
      const response = await desktopFetch(granted, "dashboard");
      if (capability.current !== granted) return;
      if (response.status === 401) {
        disconnect("Desktop link expired. Connect Desktop MT5 again.");
      } else if (!response.ok) {
        setStatus("The local trading engine is unavailable. Try again when it is online.");
      } else {
        sessionStorage.setItem(storageKey, granted);
        setConnected(true);
        setStatus("");
      }
    } catch {
      if (capability.current === granted) setStatus("Allow local network access in Chrome, then try again.");
    }
  }, [disconnect]);

  useEffect(() => {
    if (window.location.origin !== hostedOrigin) return;
    const previous = sessionStorage.getItem(storageKey);
    if (previous && capabilityPattern.test(previous)) {
      capability.current = previous;
      setApproved(true);
      void navigator.permissions?.query({name: "loopback-network" as PermissionName}).then(result => {
        if (result.state === "granted" && capability.current === previous) void finish();
      }).catch(() => {});
    }
    function receive(event: MessageEvent) {
      if (event.origin !== desktopOrigin || event.source !== popup.current ||
          event.data?.challenge !== challenge.current) return;
      if (event.data.type === "desktop-ready") {
        setStatus("Approve the connection in the desktop window.");
        popup.current?.postMessage({type: "host-verified", challenge: challenge.current}, desktopOrigin);
      } else if (event.data.type === "desktop-approved" && typeof event.data.token === "string" &&
                 capabilityPattern.test(event.data.token)) {
        capability.current = event.data.token;
        popup.current?.close();
        popup.current = null;
        setApproved(true);
        setStatus("Desktop approved. Finish the connection to allow local network access.");
      }
    }
    window.addEventListener("message", receive);
    return () => window.removeEventListener("message", receive);
  }, [finish]);

  function connect() {
    if (popup.current && !popup.current.closed) {
      popup.current.focus();
      return;
    }
    challenge.current = crypto.randomUUID();
    popup.current = window.open(`${desktopOrigin}/desktop-connect#${challenge.current}`, "_blank",
      "popup,width=530,height=650");
    setStatus(popup.current ? "Waiting for desktop approval…" : "Allow the connection popup in your browser, then try again.");
  }

  const request = useCallback((path: string, init: RequestInit) => {
    if (!capability.current) return Promise.reject(new Error("Connect Desktop MT5 again."));
    return desktopFetch(capability.current, path, init).catch(error => {
      if (init.signal?.aborted) throw error;
      throw new Error("Desktop connection unavailable. Check MT5 and the local dashboard on this PC.");
    });
  }, []);

  return {connected, approved, connect, disconnect, finish, request, status};
}
