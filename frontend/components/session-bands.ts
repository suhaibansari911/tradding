import type {IChartApi, IPanePrimitive, IPrimitivePaneView, Logical} from "lightweight-charts";
import {sessionWindows} from "./market-sessions";

type Band = {name: string; color: string; row: number; left: number; right: number};

function bandsForCandles(times: number[], step: number) {
  if (!times.length) return [];
  const segments = [{first: 0, last: 0}];
  for (let i = 1; i < times.length; i++) {
    if (times[i] !== times[i - 1] + step) segments.push({first: i, last: i});
    else segments[segments.length - 1].last = i;
  }
  const schedule = sessionWindows(times[0], times[times.length - 1] + step);
  return schedule.flatMap(({name, color, windows}, row) => windows.flatMap(({start, end}) =>
    segments.flatMap(({first, last}) => {
      const earliest = times[first];
      const overlapStart = Math.max(start, earliest);
      const overlapEnd = Math.min(end, times[last] + step);
      return overlapEnd <= overlapStart ? [] : [{
        name, color, row, left: first + (overlapStart - earliest) / step, right: first + (overlapEnd - earliest) / step,
      }];
    })));
}

export class SessionBands implements IPanePrimitive {
  private bands: Band[] = [];
  private redraw: (() => void) | undefined;
  private readonly view: IPrimitivePaneView;

  constructor(chart: IChartApi, light: boolean) {
    this.view = {
      zOrder: () => "bottom",
      renderer: () => ({
        draw: target => target.useMediaCoordinateSpace(({context, mediaSize}) => {
          const scale = chart.timeScale();
          context.font = "600 11px system-ui";
          for (const band of this.bands) {
            const left = scale.logicalToCoordinate(band.left as Logical);
            const right = scale.logicalToCoordinate(band.right as Logical);
            if (left === null || right === null || right <= 0 || left >= mediaSize.width) continue;
            const x = Math.max(0, left);
            const width = Math.min(mediaSize.width, right) - x;
            if (width <= 0) continue;
            context.fillStyle = band.color;
            context.globalAlpha = light ? 0.15 : 0.13;
            context.fillRect(x, 0, width, mediaSize.height);
            context.globalAlpha = 0.85;
            const y = 6 + band.row * 15;
            context.fillRect(x, y, width, 3);
            if (width >= context.measureText(band.name).width + 12) {
              context.fillStyle = light ? "#263740" : "#e8f0f4";
              context.fillText(band.name, x + 5, y + 13);
            }
          }
          context.globalAlpha = 1;
        }),
      }),
    };
  }

  attached({requestUpdate}: {requestUpdate: () => void}) {
    this.redraw = requestUpdate;
  }

  detached() {
    this.redraw = undefined;
  }

  paneViews() {
    return [this.view];
  }

  setCandles(times: number[], step: number) {
    this.bands = bandsForCandles(times, step);
    this.redraw?.();
  }
}
