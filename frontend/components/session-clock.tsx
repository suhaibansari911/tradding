"use client";

import {useEffect, useMemo, useState} from "react";
import {day, sessionOverlaps, sessionWindows} from "./market-sessions";

const clock = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Asia/Karachi", weekday: "short", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const time = (seconds: number) => clock.format(seconds * 1000);
function countdown(seconds: number) {
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds % 3600 / 60);
  const secondsLeft = seconds % 60;
  const withinDay = [hours % 24, minutes, secondsLeft].map(value => String(value).padStart(2, "0")).join(":");
  return hours < 24 ? withinDay : `${Math.floor(hours / 24)}d ${withinDay}`;
}

export default function SessionClock({collapsed = false}: {collapsed?: boolean}) {
  const [now, setNow] = useState<number | null>(null);
  useEffect(() => {
    const tick = () => setNow(Math.floor(Date.now() / 1000));
    const initial = window.setTimeout(tick, 0);
    const timer = window.setInterval(tick, 1000);
    return () => {window.clearTimeout(initial); window.clearInterval(timer);};
  }, []);
  const today = now === null ? null : Math.floor(now / day) * day;
  const schedule = useMemo(() => today === null ? [] : sessionWindows(today, today + 8 * day), [today]);
  const overlaps = useMemo(() => sessionOverlaps(schedule), [schedule]);
  if (now === null) return null;

  return <section className="session-clock" aria-label="Market sessions and overlaps">
    <div className="session-clock-heading"><strong>Market sessions</strong><span className="muted">Pakistan time · PKT</span></div>
    <ul className="session-grid">
      {schedule.map(({name, color, windows}) => {
        const next = windows.find(window => window.end > now);
        const open = next !== undefined && next.start <= now;
        return <li key={name}><div><strong className="session-name"><i aria-hidden="true" style={{background:color}}/>{name}</strong>
          <span className={open ? "gain" : "muted"}>{open ? "Open" : "Closed"}</span></div>
          {next && <><small>Opens {time(next.start)}</small><small>Closes {time(next.end)}</small></>}
        </li>;
      })}
    </ul>
    <details className="session-overlaps" open={!collapsed}>
      <summary>Session overlaps</summary>
      <ul>
        {overlaps.map(({names, windows}) => {
          const next = windows.find(window => window.end > now && window.start <= now + 7 * day);
          const active = next !== undefined && next.start <= now;
          return <li key={names.join("+")}><strong>{names.join(" + ")}</strong>
            {next ? <><span>{time(next.start)} → {time(next.end)}</span>
              <span className={active ? "gain" : "muted"}>
                {active ? `Active · Ends in ${countdown(next.end - now)}` :
                  `Starts in ${countdown(next.start - now)} · Lasts ${countdown(next.end - next.start)}`}
              </span></> : <span className="muted">No overlap in the next 7 days</span>}
          </li>;
        })}
      </ul>
    </details>
    <small className="muted">Regional session hours. XAUUSD availability follows Exness.</small>
  </section>;
}
