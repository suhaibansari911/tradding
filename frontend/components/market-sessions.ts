const hour = 3600;
export const day = 24 * hour;

// Match the regional session hours used by backend/app/market_context.py.
export const markets = [
  {name: "Sydney", zone: "Australia/Sydney", open: 8, close: 17, color: "#51b9e8"},
  {name: "Tokyo", zone: "Asia/Tokyo", open: 9, close: 18, color: "#b68cf2"},
  {name: "London", zone: "Europe/London", open: 8, close: 17, color: "#e5ab46"},
  {name: "New York", zone: "America/New_York", open: 8, close: 17, color: "#58c2a1"},
] as const;
type Market = typeof markets[number]["name"];
type Window = {start: number; end: number};

const marketClocks = markets.map(({zone}) => new Intl.DateTimeFormat("en-GB", {
  timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", hourCycle: "h23",
}));

function localHourToUtc(date: Date, localHour: number, formatter: Intl.DateTimeFormat) {
  const nominal = Date.UTC(date.getUTCFullYear(), date.getUTCMonth(), date.getUTCDate(), localHour);
  const parts = Object.fromEntries(formatter.formatToParts(nominal).map(({type, value}) => [type, Number(value)]));
  const displayed = Date.UTC(parts.year, parts.month - 1, parts.day, parts.hour);
  return (nominal - (displayed - nominal)) / 1000;
}

export function sessionWindows(from: number, to: number) {
  const firstDate = Math.floor(from / day) * day - day;
  const lastDate = Math.ceil(to / day) * day + day;
  return markets.map((market, index) => {
    const windows: Window[] = [];
    for (let dateSeconds = firstDate; dateSeconds <= lastDate; dateSeconds += day) {
      const date = new Date(dateSeconds * 1000);
      if (date.getUTCDay() === 0 || date.getUTCDay() === 6) continue;
      const start = localHourToUtc(date, market.open, marketClocks[index]);
      const end = localHourToUtc(date, market.close, marketClocks[index]);
      if (start < to && end > from) windows.push({start, end});
    }
    return {name: market.name, color: market.color, windows};
  });
}

export function sessionOverlaps(schedule: ReturnType<typeof sessionWindows>) {
  return schedule.flatMap(({name, windows}, i) => schedule.slice(i + 1).map(other => ({
    names: [name, other.name] as [Market, Market],
    windows: windows.flatMap(a => other.windows.flatMap(b => {
      const start = Math.max(a.start, b.start);
      const end = Math.min(a.end, b.end);
      return start < end ? [{start, end}] : [];
    })),
  })));
}
