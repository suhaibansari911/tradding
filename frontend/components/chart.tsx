"use client";

import {
  CandlestickSeries, LineStyle, createChart, createSeriesMarkers, type IChartApi,
  type IPriceLine, type ISeriesApi, type ISeriesMarkersPluginApi, type SeriesMarker, type Time, type UTCTimestamp,
} from "lightweight-charts";
import { useEffect, useMemo, useRef } from "react";
import {day, sessionWindows} from "./market-sessions";
import {SessionBands} from "./session-bands";

export type Candle = {t: number; o: number; h: number; l: number; c: number};
export type ChartPosition = {
  ticket: string; managed: boolean; side: string; open: number; sl: number; tp: number; opened_at?: number | null;
};
export type ChartDeal = {
  ticket: string; t: number; side: string; net: number; position_id?: string | null;
  entry_at?: number | null; entry_price?: number | null; price?: number | null;
};
const duration: Record<string, number> = {M1: 60, M5: 300, M15: 900, H1: 3600, H4: 14400};
const plotColors = {entry: "#b58737", profit: "#258d70", loss: "#cb5652", exit: "#9478cb"};

const point = (bar: Candle) => ({time: bar.t as UTCTimestamp, open: bar.o, high: bar.h, low: bar.l, close: bar.c});

export default function MarketChart({candles, forming, positions, deals, light, timeframe}:
  {candles: Candle[]; forming: Candle | null; positions: ChartPosition[]; deals: ChartDeal[]; light: boolean; timeframe: string}) {
  const host = useRef<HTMLDivElement>(null);
  const chartRef = useRef<IChartApi | null>(null);
  const seriesRef = useRef<ISeriesApi<"Candlestick"> | null>(null);
  const markersRef = useRef<ISeriesMarkersPluginApi<Time> | null>(null);
  const bandsRef = useRef<SessionBands | null>(null);
  const linesRef = useRef(new Map<string, {price: number; title: string; line: IPriceLine}>());
  const markerKey = useRef("");
  const lastClosed = useRef<number | null>(null);
  const lastForming = useRef<number | null>(null);
  const latestBar = forming?.t ?? candles.at(-1)?.t;
  const sessionMarkers = useMemo(() => {
    const changes = new Map<number, string[]>();
    if (latestBar === undefined) return changes;
    const step = duration[timeframe] || 900;
    for (const {name, windows} of sessionWindows(latestBar - day, latestBar + step)) {
      for (const {start, end} of windows) {
        for (const [at, action] of [[start, "opens"], [end, "closes"]] as const) {
          if (at < latestBar - day || at > latestBar) continue;
          const candle = at - at % step;
          changes.set(candle, [...(changes.get(candle) || []), `${name} ${action}`]);
        }
      }
    }
    return changes;
  }, [latestBar, timeframe]);
  useEffect(() => {
    if (!host.current) return;
    const chart = createChart(host.current, {
      autoSize: true,
      layout: {background: {color: light ? "#fffdfa" : "#171c20"}, textColor: light ? "#49555c" : "#b0bac1"},
      grid: {vertLines: {color: light ? "#ede8df" : "#252c31"}, horzLines: {color: light ? "#ede8df" : "#252c31"}},
      timeScale: {timeVisible: true, secondsVisible: false},
    });
    chartRef.current = chart;
    seriesRef.current = chart.addSeries(CandlestickSeries, {upColor: "#5ab99b", downColor: "#d9716c",
      borderVisible: false, wickUpColor: "#5ab99b", wickDownColor: "#d9716c",
      priceFormat: {type: "price", precision: 3, minMove: 0.001}});
    markersRef.current = createSeriesMarkers(seriesRef.current);
    bandsRef.current = new SessionBands(chart, light);
    seriesRef.current.getPane().attachPrimitive(bandsRef.current);
    linesRef.current.clear();
    markerKey.current = "";
    lastClosed.current = null;
    lastForming.current = null;
    return () => {
      chartRef.current = null;
      seriesRef.current = null;
      markersRef.current = null;
      bandsRef.current = null;
      chart.remove();
    };
  }, [light, timeframe]);

  useEffect(() => {
    const series = seriesRef.current;
    if (!series) return;
    const closed = candles.at(-1)?.t ?? null;
    const active = forming && (closed === null || forming.t > closed) ? forming : null;
    if (closed !== lastClosed.current || (!active && lastForming.current !== null)) {
      const first = lastClosed.current === null;
      const visible = chartRef.current?.timeScale().getVisibleRange();
      const follow = Math.abs(chartRef.current?.timeScale().scrollPosition() ?? 0) <= 2;
      series.setData((active ? [...candles, active] : candles).map(point));
      if (first) chartRef.current?.timeScale().fitContent();
      else if (follow) chartRef.current?.timeScale().scrollToRealTime();
      else if (visible) chartRef.current?.timeScale().setVisibleRange(visible);
    } else if (active) {
      series.update(point(active));
    }
    if (closed !== lastClosed.current || (active?.t ?? null) !== lastForming.current) {
      const times = candles.map(bar => bar.t);
      if (active) times.push(active.t);
      bandsRef.current?.setCandles(times, duration[timeframe] || 900);
    }
    lastClosed.current = closed;
    lastForming.current = active?.t ?? null;
  }, [candles, forming, light, timeframe]);

  useEffect(() => {
    const series = seriesRef.current;
    if (!series) return;
    const managed = positions.filter(position => position.managed);
    const levels = managed.flatMap(position => {
      const suffix = managed.length > 1 ? " #" + position.ticket.slice(-4) : "";
      return [
        {key: position.ticket + "entry", title: position.side + " entry" + suffix, price: position.open, color: plotColors.entry},
        {key: position.ticket + "sl", title: "SL" + suffix, price: position.sl, color: plotColors.loss},
        {key: position.ticket + "tp", title: "TP" + suffix, price: position.tp, color: plotColors.profit},
      ].filter(level => level.price > 0);
    });
    for (const [key, existing] of linesRef.current) {
      if (!levels.some(level => level.key === key && level.price === existing.price && level.title === existing.title)) {
        series.removePriceLine(existing.line);
        linesRef.current.delete(key);
      }
    }
    for (const level of levels) {
      if (linesRef.current.has(level.key)) continue;
      const line = series.createPriceLine({price: level.price, title: level.title, color: level.color,
        axisLabelVisible: true, lineWidth: 2, lineStyle: LineStyle.Dashed});
      linesRef.current.set(level.key, {price: level.price, title: level.title, line});
    }

    const barTimes = new Set(candles.map(bar => bar.t));
    if (forming) barTimes.add(forming.t);
    const seconds = duration[timeframe] || 900;
    const markers: SeriesMarker<UTCTimestamp>[] = [];
    for (const [bar, changes] of sessionMarkers) {
      if (!barTimes.has(bar)) continue;
      markers.push({id: "session-" + bar, time: bar as UTCTimestamp, position: "belowBar", shape: "square",
        color: light ? "#49637a" : "#a0bdd4", text: changes.join(" · ")});
    }
    const markedEntries = new Set<string>();
    const showEntry = (id: string, time: number | null | undefined, side: string) => {
      if (!time || markedEntries.has(id)) return;
      const bar = time - (time % seconds);
      if (!barTimes.has(bar)) return;
      markedEntries.add(id);
      const buy = side === "BUY";
      markers.push({id: "entry-" + id, time: bar as UTCTimestamp, position: buy ? "belowBar" : "aboveBar",
        shape: buy ? "arrowUp" : "arrowDown", color: plotColors.entry, text: side + " entry"});
    };
    for (const position of managed) showEntry(position.ticket, position.opened_at, position.side);
    for (const deal of deals) {
      if (deal.entry_price) showEntry(deal.position_id || deal.ticket, deal.entry_at, deal.side);
      const bar = deal.t - deal.t % seconds;
      if (!deal.price || !barTimes.has(bar)) continue;
      markers.push({id: "exit-" + deal.ticket, time: bar as UTCTimestamp, position: "aboveBar", shape: "circle",
        color: deal.net < 0 ? plotColors.loss : deal.net > 0 ? plotColors.profit : plotColors.exit,
        text: deal.net < 0 ? "Exit −$" + Math.abs(deal.net).toFixed(2) : "Exit +$" + deal.net.toFixed(2)});
    }
    markers.sort((a, b) => a.time - b.time);
    const key = JSON.stringify(markers);
    if (markerKey.current !== key) {
      markersRef.current?.setMarkers(markers);
      markerKey.current = key;
    }
  }, [candles, forming, positions, deals, timeframe, light, sessionMarkers]);

  return <div className="chart-wrap">
    <div className="chart" ref={host} aria-label={"XAU/USD " + timeframe + " candlestick chart with session and broker trade markers"} />
    {!candles.length && !forming && <div className="empty chart-overlay">Waiting for candles from MT5.</div>}
  </div>;
}
