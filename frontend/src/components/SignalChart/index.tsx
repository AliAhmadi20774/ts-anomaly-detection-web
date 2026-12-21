import { FullscreenExitOutlined, FullscreenOutlined } from '@ant-design/icons';
import { Alert, Button, Empty, message } from 'antd';
import { LineChart, type LineSeriesOption } from 'echarts/charts';
import { DataZoomComponent, GridComponent, MarkAreaComponent, MarkLineComponent } from 'echarts/components';
import { init, use, type EChartsType } from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import { useCallback, useEffect, useMemo, useRef, useState, type PointerEvent, type ReactNode } from 'react';
import type { SignalTraceData } from '@/services/testRuns';
import { signalPoints } from './sampling';
import { signalScreenshot } from './screenshot';
import { downloadFile } from '@/utils/testReport';
import { SignalDrawingOverlay, SignalDrawingTools, useSignalDrawing } from './Drawing';
import SignalMeasurement, { type Endpoint, type Measurement } from './Measurement';
import SectionTimeline from './SectionTimeline';
import useHorizontalPan from './useHorizontalPan';

use([LineChart, GridComponent, DataZoomComponent, MarkAreaComponent, MarkLineComponent, CanvasRenderer]);

export interface SignalSection {
  id: string;
  name: string;
  startTime: number;
  endTime: number;
  anomalyRanges: [number, number][];
  warningRanges?: [number, number][];
  criticalRanges?: [number, number][];
}

const colors = ['#1677ff', '#d97706', '#0f9d83', '#a855f7', '#e54865', '#0891b2', '#64748b', '#8b6f00'];
const number = (value: number) => Number(value.toPrecision(8)).toString();
type Zoom = { id?: string; start?: number; end?: number };
type Selection = { x: number; y: number; endX: number; endY: number };
type Drag = Selection & (({ kind: 'select' } | { kind: 'pan'; pointerId: number }) & { time: [number, number]; value: [number, number] }
  | { kind: 'measurement'; endpoint: Endpoint } | { kind: 'drawing' });
type SamplePoint = { signalId: string; sample: number };
type LinePoint = [time: number, value: number];
const defaultGrid = { left: 84, right: 24, top: 60, bottom: 56 };
const measurementSnapRadius = 8;
const zoomWindow = (zooms: Zoom[], id: string): [number, number] => {
  const zoom = zooms.find((item) => item.id === id);
  return [zoom?.start ?? 0, zoom?.end ?? 100];
};
const shiftedWindow = ([start, end]: [number, number], delta: number) => {
  const next = Math.max(0, Math.min(100 - (end - start), start + delta));
  return { start: next, end: next + end - start };
};
const zoomedWindow = ([start, end]: [number, number], factor: number, anchor: number, minimum: number) => {
  const span = end - start;
  const nextSpan = Math.max(minimum, Math.min(100, span * factor));
  if (nextSpan >= 100 - 1e-9) return { start: 0, end: 100 };
  const nextStart = Math.max(0, Math.min(100 - nextSpan, start + (span - nextSpan) * anchor));
  return { start: nextStart, end: nextStart + nextSpan };
};

function nearestSample(chart: EChartsType, signal: SignalTraceData, sampleRate: number, x: number, y: number, clamp = false) {
  let [time, value] = chart.convertFromPixel({ gridIndex: 0 }, [x, y]) as number[];
  const end = (signal.samples.length - 1) / sampleRate;
  if (!clamp && (time < 0 || time > end)) return undefined;
  const [nextTime, nextValue] = chart.convertFromPixel({ gridIndex: 0 }, [x + 1, y + 1]) as number[];
  const timePerPixel = nextTime - time;
  const valuePerPixel = nextValue - value;
  time = Math.max(0, Math.min(end, time));
  // Snap to an original sample near the line, including peaks narrower than a pixel.
  const first = Math.max(0, Math.floor((time - 6 * timePerPixel) * sampleRate));
  const last = Math.min(signal.samples.length - 1, Math.ceil((time + 6 * timePerPixel) * sampleRate));
  let sample = first;
  let distance = Infinity;
  for (let index = first; index <= last; index += 1) {
    const candidate = ((index / sampleRate - time) / timePerPixel) ** 2
      + ((signal.samples[index] - value) / valuePerPixel) ** 2;
    if (candidate < distance) { distance = candidate; sample = index; }
  }
  return Number.isFinite(distance) ? sample : undefined;
}

function nearestLineTime(chart: EChartsType, points: LinePoint[], x: number, y: number) {
  if (!points.length) return undefined;
  const [leftTime] = chart.convertFromPixel({ gridIndex: 0 }, [x - measurementSnapRadius, y]) as LinePoint;
  const [rightTime] = chart.convertFromPixel({ gridIndex: 0 }, [x + measurementSnapRadius, y]) as LinePoint;
  let low = 0;
  let high = points.length;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if (points[middle][0] < leftTime) low = middle + 1;
    else high = middle;
  }

  const project = (point: LinePoint) => chart.convertToPixel({ gridIndex: 0 }, point) as [number, number];
  let best: { time: number; distance: number } | undefined;
  const first = Math.max(0, low - 1);
  let [fromX, fromY] = project(points[first]);
  for (let index = first; index < points.length && points[index][0] <= rightTime; index += 1) {
    const next = points[index + 1] ?? points[index];
    const [toX, toY] = next === points[index] ? [fromX, fromY] : project(next);
    const dx = toX - fromX;
    const dy = toY - fromY;
    const lengthSquared = dx ** 2 + dy ** 2;
    const fraction = lengthSquared ? Math.max(0, Math.min(1, ((x - fromX) * dx + (y - fromY) * dy) / lengthSquared)) : 0;
    const distance = (x - (fromX + fraction * dx)) ** 2 + (y - (fromY + fraction * dy)) ** 2;
    const fromTime = points[index][0];
    if (distance <= measurementSnapRadius ** 2 && (!best || distance < best.distance)) {
      best = { time: fromTime + fraction * (next[0] - fromTime), distance };
    }
    [fromX, fromY] = [toX, toY];
  }
  return best;
}

export default function SignalChart({
  signals, sampleRate, testName, testSelector, sections, showSectionTimeline = false, allowFullscreen = false,
  showTestName = true, showDrawingTools = true, showTimeRange = true, initialVisibleSignalIds,
}: {
  signals: SignalTraceData[]; sampleRate: number; testName: string; testSelector?: ReactNode; sections?: SignalSection[];
  showSectionTimeline?: boolean; allowFullscreen?: boolean;
  showTestName?: boolean; showDrawingTools?: boolean; showTimeRange?: boolean;
  initialVisibleSignalIds?: ReadonlySet<string>;
}) {
  const host = useRef<HTMLDivElement>(null);
  const header = useRef<HTMLDivElement>(null);
  const grid = useRef({ ...defaultGrid }).current;
  const chart = useRef<EChartsType | null>(null);
  const renderedLines = useRef(new Map<string, LinePoint[]>());
  const timeWindowRef = useRef<[number, number]>([0, 100]);
  const [timelineBounds, setTimelineBounds] = useState<{ left: number; right: number }>();
  const horizontalPan = useHorizontalPan(chart, timeWindowRef);
  const workspace = useRef<HTMLDivElement>(null);
  const [fullscreen, setFullscreen] = useState(false);
  const drawing = useSignalDrawing(chart, grid);
  const [capturing, setCapturing] = useState(false);
  const redraw = useRef<(resetValueZoom?: boolean) => void>(() => {});
  const [selected, setSelected] = useState(() => signals
    .filter((signal) => signal.samples.length && (!initialVisibleSignalIds || initialVisibleSignalIds.has(signal.id)))
    .map((signal) => signal.id));
  const selectedRef = useRef(selected);
  const sectionsRef = useRef(sections);
  const showSectionTimelineRef = useRef(showSectionTimeline);
  const signalKey = useMemo(() => signals.map((signal) => signal.id).join('\0'), [signals]);
  const previousSignalKey = useRef(signalKey);
  const [panning, setPanning] = useState(false);
  const [selection, setSelection] = useState<Selection>();
  const [hovered, setHovered] = useState<SamplePoint>();
  const [measurement, setMeasurement] = useState<Measurement>();
  const measurementRef = useRef<Measurement | undefined>(undefined);
  const [viewRevision, setViewRevision] = useState(0);
  const drag = useRef<Drag | undefined>(undefined);
  const [timeWindow, setTimeWindow] = useState<[number, number]>([0, 100]);
  const validRate = Number.isFinite(sampleRate) && sampleRate > 0;
  const traces = useMemo(() => signals.map((signal, index) => {
    let min = Infinity;
    let max = -Infinity;
    for (const value of signal.samples) { min = Math.min(min, value); max = Math.max(max, value); }
    return { ...signal, min, max, color: colors[index % colors.length] };
  }), [signals]);
  const sampleCount = Math.max(0, ...signals.map((signal) => signal.samples.length));
  const duration = validRate ? Math.max(0, sampleCount - 1) / sampleRate : 0;
  const timeMax = validRate ? Math.max(duration, 1 / sampleRate) : 1;
  const updateHover = useCallback((next?: SamplePoint) => {
    setHovered((current) => current?.signalId === next?.signalId && current?.sample === next?.sample ? current : next);
  }, []);
  const updateMeasurement = useCallback((next?: Measurement) => {
    measurementRef.current = next;
    setMeasurement(next);
  }, []);
  const cancelDrag = useCallback(() => {
    drag.current = undefined; setSelection(undefined); setPanning(false); drawing.cancel();
  }, [drawing.cancel]);

  useEffect(() => {
    if (!allowFullscreen) return;
    const isFullscreen = () => workspace.current !== null && document.fullscreenElement === workspace.current;
    const onFullscreenChange = () => setFullscreen(isFullscreen());
    const onFullscreenEscape = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || !isFullscreen()) return;
      event.preventDefault();
      event.stopPropagation();
      void document.exitFullscreen().catch(() => message.error('Could not exit fullscreen.'));
    };
    document.addEventListener('fullscreenchange', onFullscreenChange);
    window.addEventListener('keydown', onFullscreenEscape, true);
    return () => {
      document.removeEventListener('fullscreenchange', onFullscreenChange);
      window.removeEventListener('keydown', onFullscreenEscape, true);
    };
  }, [allowFullscreen]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key !== 'Escape' || (!horizontalPan.activeRef.current && !measurementRef.current && drawing.modeRef.current === 'pointer' && !drawing.menuOpenRef.current)) return;
      event.preventDefault();
      event.stopPropagation();
      if (horizontalPan.activeRef.current) horizontalPan.stop();
      else if (drawing.menuOpenRef.current) drawing.setMenuOpen(false);
      else {
        cancelDrag();
        if (drawing.modeRef.current !== 'pointer') drawing.setMode('pointer');
        else updateMeasurement();
      }
      updateHover();
      host.current?.closest<HTMLElement>('[role="dialog"]')?.focus({ preventScroll: true });
    };
    document.addEventListener('keydown', onKeyDown, true);
    return () => document.removeEventListener('keydown', onKeyDown, true);
  }, [cancelDrag, updateMeasurement, updateHover, drawing.modeRef, drawing.menuOpenRef, drawing.setMenuOpen, drawing.setMode, horizontalPan.activeRef, horizontalPan.stop]);

  useEffect(() => {
    if (!host.current || !validRate || !sampleCount) return;
    const instance = init(host.current, undefined, { renderer: 'canvas' });
    chart.current = instance;
    timeWindowRef.current = [0, 100];
    setTimeWindow([0, 100]);
    horizontalPan.stop();
    let seriesIds: (string | undefined)[] = [];
    const currentTime = () => zoomWindow(instance.getOption().dataZoom as Zoom[], 'time-inside');
    const draw = (resetValueZoom = false) => {
      updateHover();
      const visible = traces.filter((signal) => selectedRef.current.includes(signal.id));
      const [start, end] = currentTime();
      const firstSample = Math.max(0, Math.floor(start / 100 * timeMax * sampleRate) - 1);
      const lastSample = Math.ceil(end / 100 * timeMax * sampleRate) + 1;
      let low = Infinity;
      let high = -Infinity;
      const lines = new Map<string, LinePoint[]>();
      const series: LineSeriesOption[] = visible.map((signal) => {
        low = Math.min(low, signal.min);
        high = Math.max(high, signal.max);
        const last = Math.min(lastSample, signal.samples.length - 1);
        const data: LinePoint[] = firstSample <= last
          ? signalPoints(signal.samples, firstSample, last, Math.max(300, instance.getWidth()))
            .map((point) => [point.sample / sampleRate, point.value])
          : [];
        lines.set(signal.id, data);
        return { id: signal.id, name: signal.name, type: 'line', data, showSymbol: data.length === 1,
          triggerEvent: 'line',
          symbolSize: 6, smooth: false, animation: false, lineStyle: { width: 1.6, color: signal.color },
          itemStyle: { color: signal.color }, emphasis: { disabled: true }, clip: true };
      });
      if (!Number.isFinite(low)) { low = 0; high = 1; }
      const padding = (high - low || Math.abs(high) || 1) * 0.06;
      const activeSections = sectionsRef.current;
      const timelineEnabled = showSectionTimelineRef.current;
      const regions: NonNullable<LineSeriesOption['markArea']>['data'] = [];
      for (const section of timelineEnabled ? [] : activeSections ?? []) {
        regions.push([
          { name: section.name, xAxis: section.startTime, itemStyle: { color: 'transparent' },
            label: { show: true, position: 'insideTop', color: '#667085', fontSize: 11 } },
          { xAxis: section.endTime },
        ]);
      }
      // Draw warnings first so critical regions remain visible where sections overlap.
      for (const section of activeSections ?? []) {
        for (const [start, end] of section.warningRanges ?? []) regions.push([
          { xAxis: start, itemStyle: { color: 'rgba(250,173,20,0.22)' } }, { xAxis: end },
        ]);
      }
      for (const section of activeSections ?? []) {
        for (const [start, end] of section.criticalRanges ?? section.anomalyRanges) regions.push([
          { xAxis: start, itemStyle: { color: 'rgba(239,68,68,0.14)' } }, { xAxis: end },
        ]);
      }
      if (activeSections?.length) series.push({
        id: 'analysis-sections', type: 'line', data: [], silent: true,
        // Keep saved decision overlays independent of signal visibility and sampling.
        markArea: { silent: true, label: { show: false }, data: regions },
        markLine: { silent: true, symbol: 'none', label: { show: false },
          lineStyle: { color: '#98a2b3', type: 'dashed', width: 1 },
          data: [...new Set(activeSections.flatMap((section) => [section.startTime, section.endTime]))].map((xAxis) => ({ xAxis })) },
      });
      instance.setOption({
        yAxis: { min: low - padding, max: high + padding }, series,
        ...(resetValueZoom ? { dataZoom: [{ id: 'value-inside', start: 0, end: 100 }] } : {}),
      }, { replaceMerge: ['series'] });
      renderedLines.current = lines;
      if (timelineEnabled) {
        const left = instance.convertToPixel({ xAxisIndex: 0 }, start / 100 * timeMax) as number;
        const right = instance.getWidth() - (instance.convertToPixel({ xAxisIndex: 0 }, end / 100 * timeMax) as number);
        if (Number.isFinite(left) && Number.isFinite(right)) {
          setTimelineBounds((previous) => previous?.left === left && previous.right === right ? previous : { left, right });
        }
      }
      seriesIds = (instance.getOption().series as { id?: string }[]).map((series) => series?.id);
      setViewRevision((revision) => revision + 1);
    };
    const updateGridTop = () => {
      grid.top = Math.max(defaultGrid.top, (header.current?.getBoundingClientRect().height ?? 0) + 24);
    };
    updateGridTop();
    instance.setOption({
      animation: false,
      grid,
      xAxis: { type: 'value', name: 'Time (s)', nameLocation: 'middle', nameGap: 30, min: 0, max: timeMax,
        axisLabel: { formatter: number, hideOverlap: true }, splitLine: { lineStyle: { color: '#eef1f5' } } },
      yAxis: { type: 'value', scale: true, axisLabel: { formatter: number, showMinLabel: false, showMaxLabel: false },
        splitLine: { lineStyle: { color: '#e8edf3' } } },
      dataZoom: [
        { id: 'time-inside', type: 'inside', xAxisIndex: 0, filterMode: 'none', minValueSpan: 1 / sampleRate,
          zoomOnMouseWheel: false, moveOnMouseMove: false, moveOnMouseWheel: false },
        { id: 'value-inside', type: 'inside', yAxisIndex: 0, filterMode: 'none', zoomOnMouseWheel: false,
          moveOnMouseMove: false, moveOnMouseWheel: false },
      ],
      series: [],
    });
    redraw.current = draw;
    draw();
    const onZoom = () => {
      const current = currentTime();
      timeWindowRef.current = current;
      setTimeWindow(current);
      draw();
    };
    instance.on('datazoom', onZoom);
    const viewport = host.current.parentElement!;
    const onWheel = (event: WheelEvent) => {
      const rect = viewport.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      if (!instance.containPixel({ gridIndex: 0 }, [x, y]) || !event.deltaY) return;
      event.preventDefault();
      event.stopPropagation();
      horizontalPan.stop();
      const activeDrag = drag.current;
      if (activeDrag && activeDrag.kind !== 'pan') return;
      // Wheel events may omit button state. Capture ends even when a release event is missed.
      if (activeDrag?.kind === 'pan' && !viewport.hasPointerCapture(activeDrag.pointerId)) cancelDrag();
      // Normalize mouse/trackpad units and cap individual wheel bursts. Reciprocal
      // factors make equal scrolls in opposite directions restore the same view.
      const pixels = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? rect.height : 1);
      const factor = Math.exp(Math.max(-120, Math.min(120, pixels)) * 0.0015);
      const zooms = instance.getOption().dataZoom as Zoom[];
      const zoom = (id: string, anchor: number, minimum: number) => ({
        dataZoomId: id, ...zoomedWindow(zoomWindow(zooms, id), factor, anchor, minimum),
      });
      instance.dispatchAction({ type: 'dataZoom', batch: [
        zoom('time-inside', (x - grid.left) / (instance.getWidth() - grid.left - grid.right), Math.min(100, 100 / Math.max(1, sampleCount - 1))),
        zoom('value-inside', 1 - (y - grid.top) / (instance.getHeight() - grid.top - grid.bottom), 0.0001),
      ] });
      const pan = drag.current;
      if (pan?.kind === 'pan') {
        // Continue dragging from the wheel-adjusted view without jumping back to the old scale.
        const appliedZooms = instance.getOption().dataZoom as Zoom[];
        drag.current = { ...pan, x, y, time: zoomWindow(appliedZooms, 'time-inside'), value: zoomWindow(appliedZooms, 'value-inside') };
      }
    };
    viewport.addEventListener('wheel', onWheel, { capture: true, passive: false });
    const clearHover = () => updateHover();
    const onHover = (parameters: unknown) => {
      const event = parameters as { seriesIndex?: number; event?: { offsetX: number; offsetY: number } };
      if (drag.current || horizontalPan.activeRef.current || event.seriesIndex == null || !event.event) return clearHover();
      const { offsetX: x, offsetY: y } = event.event;
      if (!instance.containPixel({ gridIndex: 0 }, [x, y])) return clearHover();
      const signal = traces.find((trace) => trace.id === seriesIds[event.seriesIndex!]);
      if (!signal || !selectedRef.current.includes(signal.id)) return clearHover();
      const sample = nearestSample(instance, signal, sampleRate, x, y);
      if (sample === undefined) return clearHover();
      updateHover({ signalId: signal.id, sample });
    };
    instance.on('mousemove', onHover);
    instance.on('mouseout', clearHover);
    instance.getZr().on('globalout', clearHover);
    const observer = new ResizeObserver(() => {
      if (instance.getWidth() !== viewport.clientWidth || instance.getHeight() !== viewport.clientHeight) horizontalPan.stop();
      updateGridTop();
      instance.resize();
      instance.setOption({ grid });
      draw();
    });
    observer.observe(host.current);
    if (header.current) observer.observe(header.current);
    return () => {
      viewport.removeEventListener('wheel', onWheel, true);
      observer.disconnect();
      instance.off('datazoom', onZoom);
      instance.off('mousemove', onHover);
      instance.off('mouseout', clearHover);
      instance.getZr().off('globalout', clearHover);
      instance.dispose();
      chart.current = null;
      redraw.current = () => {};
    };
  }, [traces, sampleRate, sampleCount, timeMax, validRate, updateHover, grid, horizontalPan.activeRef, horizontalPan.stop, cancelDrag]);

  useEffect(() => {
    if (sectionsRef.current === sections && showSectionTimelineRef.current === showSectionTimeline) return;
    sectionsRef.current = sections;
    showSectionTimelineRef.current = showSectionTimeline;
    redraw.current(false);
  }, [sections, showSectionTimeline]);

  useEffect(() => {
    if (previousSignalKey.current === signalKey) return;
    previousSignalKey.current = signalKey;
    setSelected(signals
      .filter((signal) => signal.samples.length && (!initialVisibleSignalIds || initialVisibleSignalIds.has(signal.id)))
      .map((signal) => signal.id));
  }, [signalKey, signals, initialVisibleSignalIds]);

  useEffect(() => {
    selectedRef.current = selected;
    if (measurementRef.current && !selected.includes(measurementRef.current.signalId)) updateMeasurement();
    redraw.current(true);
  }, [selected, updateMeasurement]);

  const changePoint = (endpoint: Endpoint, sample: number) => {
    const current = measurementRef.current;
    const signal = current && traces.find((trace) => trace.id === current.signalId);
    if (current && signal) updateMeasurement({ ...current, [endpoint]: Math.max(0, Math.min(signal.samples.length - 1, sample)) });
  };

  const reset = () => chart.current?.dispatchAction({ type: 'dataZoom', batch: [
    { dataZoomId: 'time-inside', start: 0, end: 100 }, { dataZoomId: 'value-inside', start: 0, end: 100 },
  ] });
  const point = (event: PointerEvent<HTMLDivElement>) => {
    const rect = event.currentTarget.getBoundingClientRect();
    return { x: event.clientX - rect.left, y: event.clientY - rect.top };
  };
  const beginSelection = (event: PointerEvent<HTMLDivElement>) => {
    if (!chart.current) return;
    if (horizontalPan.activeRef.current) {
      event.preventDefault(); event.stopPropagation(); horizontalPan.stop(); return;
    }
    if (event.button !== 0 && event.button !== 1 && event.button !== 2) return;
    const { x, y } = point(event);
    if (!chart.current.containPixel({ gridIndex: 0 }, [x, y])) return;
    event.preventDefault();
    event.stopPropagation();
    if (event.button === 1) {
      cancelDrag();
      updateHover();
      horizontalPan.start(x, y);
      return;
    }
    const endpoint = (event.target as Element).closest('[data-measurement-point]')?.getAttribute('data-measurement-point') as Endpoint | null;
    const current = measurementRef.current;
    if (event.button === 0 && event.shiftKey) {
      const measuredSignalId = current?.b === undefined ? current?.signalId : undefined;
      let candidate: SamplePoint | undefined;
      let distance = Infinity;
      for (const [signalId, points] of renderedLines.current) {
        if (measuredSignalId && signalId !== measuredSignalId) continue;
        const hit = nearestLineTime(chart.current, points, x, y);
        if (!hit || hit.distance > distance) continue;
        candidate = { signalId, sample: Math.round(hit.time * sampleRate) };
        distance = hit.distance;
      }
      if (!candidate && endpoint && current) candidate = { signalId: current.signalId, sample: current[endpoint]! };
      if (candidate) {
        if (!current || current.b !== undefined) updateMeasurement({ signalId: candidate.signalId, a: candidate.sample });
        else if (current.signalId === candidate.signalId) updateMeasurement({ ...current, b: candidate.sample });
      }
      updateHover();
      return;
    }
    event.currentTarget.setPointerCapture(event.pointerId);
    if (event.button === 0 && endpoint && current) {
      drag.current = { kind: 'measurement', endpoint, x, y, endX: x, endY: y };
      setPanning(true);
      updateHover();
      return;
    }
    if (event.button === 0 && drawing.modeRef.current !== 'pointer') {
      drag.current = { kind: 'drawing', x, y, endX: x, endY: y };
      drawing.start(x, y);
      updateHover();
      return;
    }
    const zooms = chart.current.getOption().dataZoom as Zoom[];
    drag.current = { x, y, endX: x, endY: y,
      ...(event.button === 2 ? { kind: 'pan', pointerId: event.pointerId } : { kind: 'select' }),
      time: zoomWindow(zooms, 'time-inside'), value: zoomWindow(zooms, 'value-inside') };
    if (event.button === 0) setSelection(drag.current);
    setPanning(event.button === 2);
    updateHover();
  };
  const moveSelection = (event: PointerEvent<HTMLDivElement>) => {
    if (horizontalPan.activeRef.current) {
      horizontalPan.move(point(event).x);
      event.preventDefault(); event.stopPropagation(); return;
    }
    if (drag.current?.kind === 'pan' && (event.buttons & 2) === 0) cancelDrag();
    if (!drag.current || !chart.current) return;
    event.preventDefault();
    event.stopPropagation();
    const { x, y } = point(event);
    drag.current = { ...drag.current, endX: x, endY: y };
    if (drag.current.kind === 'drawing') drawing.move(x, y);
    else if (drag.current.kind === 'measurement') {
      const current = measurementRef.current;
      const signal = current && traces.find((trace) => trace.id === current.signalId);
      if (signal) {
        const sample = nearestSample(chart.current, signal, sampleRate, x, y, true);
        if (sample !== undefined) changePoint(drag.current.endpoint, sample);
      }
    } else if (drag.current.kind === 'select') setSelection(drag.current);
    else {
      const { time, value } = drag.current;
      chart.current.dispatchAction({ type: 'dataZoom', batch: [
        { dataZoomId: 'time-inside', ...shiftedWindow(time, -(x - drag.current.x) / (chart.current.getWidth() - grid.left - grid.right) * (time[1] - time[0])) },
        { dataZoomId: 'value-inside', ...shiftedWindow(value, (y - drag.current.y) / (chart.current.getHeight() - grid.top - grid.bottom) * (value[1] - value[0])) },
      ] });
    }
  };
  const endSelection = (event: PointerEvent<HTMLDivElement>) => {
    const area = drag.current;
    if (area?.kind === 'drawing') drawing.finish();
    cancelDrag();
    if (!area || !chart.current) return;
    event.currentTarget.releasePointerCapture(event.pointerId);
    if (area.kind !== 'select' || Math.abs(area.endX - area.x) < 5 || Math.abs(area.endY - area.y) < 5) return;
    const clampPoint = (x: number, y: number) => [
      Math.max(grid.left, Math.min(chart.current!.getWidth() - grid.right, x)),
      Math.max(grid.top, Math.min(chart.current!.getHeight() - grid.bottom, y)),
    ];
    const from = chart.current.convertFromPixel({ gridIndex: 0 }, clampPoint(area.x, area.y)) as number[];
    const to = chart.current.convertFromPixel({ gridIndex: 0 }, clampPoint(area.endX, area.endY)) as number[];
    chart.current.dispatchAction({ type: 'dataZoom', batch: [
      { dataZoomId: 'time-inside', startValue: Math.max(0, Math.min(from[0], to[0])), endValue: Math.min(timeMax, Math.max(from[0], to[0])) },
      { dataZoomId: 'value-inside', startValue: Math.min(from[1], to[1]), endValue: Math.max(from[1], to[1]) },
    ] });
  };

  const screenshot = async () => {
    if (!chart.current || !workspace.current) return;
    setCapturing(true);
    try { downloadFile(await signalScreenshot(chart.current, workspace.current), `${testName}_signals.png`); }
    catch { message.error('Could not save screenshot.'); }
    finally { setCapturing(false); }
  };

  const toggleFullscreen = async () => {
    const element = workspace.current;
    if (!element) return;
    try {
      if (document.fullscreenElement === element) await document.exitFullscreen();
      else await element.requestFullscreen();
    } catch { message.error('Could not change fullscreen mode.'); }
  };

  if (!signals.length || !validRate) return <div className="signal-workspace">
    <div className="signal-legend">{testSelector}</div>
    <div className="signal-workspace-message">{!signals.length ? <Empty description="No signals stored for this test" />
      : <Alert type="error" showIcon title="A valid sample rate is required to plot signals against time." />}</div>
  </div>;
  const hoveredSignal = hovered && traces.find((signal) => signal.id === hovered.signalId);
  const measuredSignal = measurement && selected.includes(measurement.signalId) && traces.find((signal) => signal.id === measurement.signalId);
  const available = traces.filter((signal) => signal.samples.length);
  const allVisible = available.length > 0 && available.every((signal) => selected.includes(signal.id));

  return <div ref={workspace} className="signal-workspace">
    <div ref={header} className={`signal-chart-header${allowFullscreen ? ' has-fullscreen-control' : ''}`}>
      <div className="signal-legend" role="group" aria-label="Signals">
        {testSelector ?? (showTestName && <span className="signal-test-name">{testName}</span>)}
        {traces.map((signal) => {
          const visible = selected.includes(signal.id);
          return <button type="button" key={signal.id} className={`signal-toggle${visible ? ' is-visible' : ''}`}
            aria-pressed={visible} disabled={!signal.samples.length}
            onClick={() => setSelected((current) => current.includes(signal.id) ? current.filter((id) => id !== signal.id) : [...current, signal.id])}>
            <span className="signal-color" aria-hidden="true" style={{ background: visible ? signal.color : '#b5bdc9' }} />
            <span>{signal.name}</span>
          </button>;
        })}
        <button type="button" className="signal-toggle signal-toggle-all" disabled={!available.length}
          onClick={() => setSelected(allVisible ? [] : available.map((signal) => signal.id))}>
          {allVisible ? 'Hide all' : 'Show all'}
        </button>
        {showDrawingTools && <SignalDrawingTools drawing={drawing} onScreenshot={screenshot} busy={capturing} disabled={!sampleCount} />}
      </div>
      {allowFullscreen && <Button size="small" className="signal-fullscreen-toggle"
        icon={fullscreen ? <FullscreenExitOutlined aria-hidden="true" /> : <FullscreenOutlined aria-hidden="true" />}
        onClick={toggleFullscreen} disabled={!sampleCount}>
        {fullscreen ? 'Exit fullscreen' : 'Fullscreen'}
      </Button>}
      {showSectionTimeline && !!sections?.length && <SectionTimeline sections={sections}
        start={timeWindow[0] / 100 * timeMax} end={timeWindow[1] / 100 * timeMax}
        left={timelineBounds?.left ?? grid.left} right={timelineBounds?.right ?? grid.right} />}
    </div>
      <div className={`signal-chart-viewport${panning ? ' is-panning' : ''}${drawing.mode === 'eraser' ? ' is-erasing' : ''}${horizontalPan.anchor ? ' is-horizontal-scrolling' : ''}`}
        onPointerDownCapture={beginSelection} onPointerMoveCapture={moveSelection} onPointerUpCapture={endSelection}
        onPointerCancel={cancelDrag} onLostPointerCapture={cancelDrag}
        onPointerLeave={horizontalPan.stop}
        onMouseDownCapture={(event) => { if (event.button === 1) event.preventDefault(); }}
        onAuxClick={(event) => { if (event.button === 1) event.preventDefault(); }}
        onContextMenu={(event) => event.preventDefault()} onDoubleClick={(event) => {
          if (event.button === 0 && drawing.modeRef.current === 'pointer' && !event.shiftKey && !(event.target as Element).closest('[data-measurement-point]')) reset();
        }}>
        <div ref={host} className="signal-chart-canvas" role="img" aria-label="Signal chart" />
        {horizontalPan.anchor && <svg className="signal-horizontal-anchor" role="img" aria-label="Horizontal scrolling" width="26" height="26"
          viewBox="0 0 26 26" style={{ left: horizontalPan.anchor.x - 13, top: horizontalPan.anchor.y - 13 }}>
          <circle cx="13" cy="13" r="12" fill="#fffffff2" stroke="#667085" />
          <path d="M9 9 5 13 9 17 M17 9 21 13 17 17" fill="none" stroke="#344054" strokeWidth="1.5" />
          <circle cx="13" cy="13" r="1.5" fill="#344054" />
        </svg>}
        {chart.current && <SignalDrawingOverlay items={drawing.items} draft={drawing.draft} chart={chart.current} grid={grid} revision={viewRevision} />}
        {measurement && measuredSignal && chart.current && <SignalMeasurement measurement={measurement} signal={measuredSignal}
          sampleRate={sampleRate} chart={chart.current} grid={grid} revision={viewRevision} onPointChange={changePoint} />}
        {!selected.length && <div className="signal-chart-empty"><Empty description={sampleCount ? 'No signals visible' : 'No samples stored for this test'} /></div>}
        {selection && <div className="signal-chart-selection" style={{ left: Math.min(selection.x, selection.endX), top: Math.min(selection.y, selection.endY),
          width: Math.abs(selection.endX - selection.x), height: Math.abs(selection.endY - selection.y) }} />}
      </div>
      {hovered && hoveredSignal && <div className="signal-hover-readout" role="tooltip" aria-label="Signal coordinates">
        <strong style={{ color: hoveredSignal.color }}>{hoveredSignal.name}</strong>
        <span>Time: {number(hovered.sample / sampleRate)} s</span>
        <span>Value: {number(hoveredSignal.samples[hovered.sample])}</span>
      </div>}
      {showTimeRange && <div className="signal-time-range">
        <span aria-label="Visible time range">Time: {number(timeWindow[0] / 100 * timeMax)}–{number(timeWindow[1] / 100 * timeMax)} s</span>
      </div>}
  </div>;
}
