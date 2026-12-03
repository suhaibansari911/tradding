"use client";

import {useCallback, useEffect, useRef, useState} from "react";

export const desktopOrigin = "http://127.0.0.1:3030";
export const hostedOrigin = "https://tradding-ashy.vercel.app";
export const pairingId = /^[0-9a-f-]{36}$/;

type Reply = {id: string; status: number; body: unknown};
type Pending = {finish: (response: Response) => void; fail: (error: Error) => void; timer: number};
const disconnected = "Desktop disconnected. Open the local dashboard and pair again.";

export function useDesktopPairing() {
  const popup = useRef<Window | null>(null);
  const challenge = useRef("");
  const port = useRef<MessagePort | null>(null);
  const pending = useRef(new Map<string, Pending>());
  const [connected, setConnected] = useState(false);
  const [status, setStatus] = useState("");

  const disconnect = useCallback((message = "") => {
    popup.current?.close();
    popup.current = null;
    port.current?.close();
    port.current = null;
    for (const request of pending.current.values()) {
      window.clearTimeout(request.timer);
      request.fail(new Error(disconnected));
    }
    pending.current.clear();
    setConnected(false);
    setStatus(message);
  }, []);

  useEffect(() => {
    function receive(event: MessageEvent) {
      if (event.origin !== desktopOrigin || event.source !== popup.current ||
          !event.data || event.data.challenge !== challenge.current) return;
      if (event.data.type === "desktop-ready") {
        setStatus("Approve the connection in the desktop window.");
        popup.current?.postMessage({type: "host-verified", challenge: challenge.current}, desktopOrigin);
      } else if (event.data.type === "desktop-connected" && event.ports.length === 1 && !port.current) {
        port.current = event.ports[0];
        port.current.onmessage = ({data}: MessageEvent<Reply>) => {
          if (!data || typeof data.id !== "string" || !Number.isInteger(data.status) ||
              data.status < 200 || data.status > 599) return;
          const request = pending.current.get(data.id);
          if (!request) return;
          pending.current.delete(data.id);
          window.clearTimeout(request.timer);
          const noBody = [204, 205, 304].includes(data.status);
          request.finish(noBody ? new Response(null, {status: data.status}) :
            Response.json(data.body ?? {}, {status: data.status}));
        };
        setConnected(true);
        setStatus("");
      }
    }
    const check = window.setInterval(() => {
      if (popup.current?.closed) disconnect(disconnected);
    }, 1000);
    const closeOnLeave = () => disconnect();
    window.addEventListener("message", receive);
    window.addEventListener("pagehide", closeOnLeave);
    return () => {
      window.clearInterval(check);
      window.removeEventListener("message", receive);
      window.removeEventListener("pagehide", closeOnLeave);
      disconnect();
    };
  }, [disconnect]);

  function connect() {
    if (popup.current && !popup.current.closed) {
      popup.current.focus();
      return;
    }
    challenge.current = crypto.randomUUID();
    popup.current = window.open(`${desktopOrigin}/desktop-connect#${challenge.current}`, "_blank",
      "popup,width=530,height=650");
    setStatus(popup.current ? "Open the local dashboard on this PC if the connection window does not load." :
      "Allow the connection popup in your browser, then try again.");
  }

  const request = useCallback((path: string, init: RequestInit): Promise<Response> => {
    const current = port.current;
    if (!current || !popup.current || popup.current.closed) return Promise.reject(new Error(disconnected));
    return new Promise((finish, fail) => {
      const id = crypto.randomUUID();
      const timer = window.setTimeout(() => {
        pending.current.delete(id);
        fail(new Error("Desktop request timed out. Check the local dashboard before retrying a trade action."));
      }, path === "backtest" ? 60_000 : 10_000);
      pending.current.set(id, {finish, fail, timer});
      current.postMessage({id, path, method: init.method || "GET", body: init.body});
    });
  }, []);

  return {connected, connect, disconnect, request, status};
}
