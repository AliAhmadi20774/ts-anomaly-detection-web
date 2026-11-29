import { LineChart, type LineSeriesOption } from 'echarts/charts';
import { DataZoomComponent, GraphicComponent, GridComponent, LegendComponent, MarkAreaComponent, MarkLineComponent, TooltipComponent } from 'echarts/components';
import { init, use } from 'echarts/core';
import { CanvasRenderer } from 'echarts/renderers';
import { useEffect, useRef, useState } from 'react';
import type { ReportTest } from '@/services/batchAnalyses';

use([LineChart, GridComponent, GraphicComponent, LegendComponent, DataZoomComponent, MarkAreaComponent, MarkLineComponent, TooltipComponent, CanvasRenderer]);
const colors = ['#1677ff', '#0f9d83', '#a855f7', '#d97706', '#0891b2'];

export default function ReportChart({ test }: { test: ReportTest }) {
  const host = useRef<HTMLDivElement>(null);
  const [selection, setSelection] = useState<{ left: number; width: number }>();
  useEffect(() => {
    const node = host.current;
    if (!node) return;
    const chart = init(node, undefined, { renderer: 'canvas' });
    const sections = test.sections.filter((section) => section.window_count > 0);
    const series: LineSeriesOption[] = test.signals.filter((signal) => signal.points.length).map((signal, index) => ({
      name: signal.name, type: 'line', data: signal.points, showSymbol: false,
      lineStyle: { width: 1.5, color: colors[index % colors.length] }, itemStyle: { color: colors[index % colors.length] },
      ...(index === 0 ? {
        markArea: { silent: true, itemStyle: { color: 'rgba(239,68,68,0.18)' }, data: sections.flatMap((section) =>
          section.anomaly_ranges.map(([start, end]) => [{ xAxis: start }, { xAxis: end }])) },
        markLine: { silent: true, symbol: 'none', label: { show: false }, lineStyle: { color: '#94a3b8', type: 'dashed', width: 1 },
          data: [...new Set(sections.flatMap((section) => [section.start_time_s!, section.end_time_s!]))].map((xAxis) => ({ xAxis })) },
      } : {}),
    }));
    const end = Math.max(0.001, ...test.signals.map((signal) => signal.points.at(-1)?.[0] ?? 0),
      ...sections.map((section) => section.end_time_s ?? 0));
    // Legacy's report reserves a band above the signal for vertical section names.
    const top = Math.max(130, ...sections.map((section) => Math.min(230, section.name.length * 6 + 40)));
    chart.setOption({
      animation: false,
      legend: { bottom: 12, right: 60, type: 'scroll', data: test.signals.map((signal) => signal.name) },
      tooltip: { trigger: 'item', confine: true, renderMode: 'richText',
        valueFormatter: (value: unknown) => typeof value === 'number' ? Number(value.toPrecision(7)).toString() : String(value) },
      grid: { left: 60, right: 60, top, bottom: 84 },
      xAxis: { type: 'value', min: 0, max: end, name: 'Time (s)', nameLocation: 'middle', nameGap: 28,
        axisLabel: { hideOverlap: true }, splitLine: { show: false } },
      yAxis: { type: 'value', name: 'Amplitude', nameLocation: 'middle', nameRotate: 90, nameGap: 44,
        scale: true, splitLine: { lineStyle: { color: '#d7e2ee', type: 'dashed' } } },
      dataZoom: [
        { id: 'report-time', type: 'inside', xAxisIndex: 0, start: 0, end: 100,
          zoomOnMouseWheel: false, moveOnMouseMove: false, moveOnMouseWheel: false },
      ], series,
    });
    const drawLabels = () => {
      chart.setOption({ graphic: sections.map((section) => {
        const x = Number(chart.convertToPixel({ xAxisIndex: 0 }, (section.start_time_s! + section.end_time_s!) / 2));
        return { id: section.id, type: 'text', x, y: top - 10, rotation: Math.PI / 2, silent: true,
          invisible: x < 60 || x > node.clientWidth - 60,
          style: { text: section.name, fill: section.decision === 'anomaly' ? '#dc2626' : '#1f4e79',
            font: '10px "Segoe UI", sans-serif', align: 'left', verticalAlign: 'middle' } };
      }) });
    };
    drawLabels();
    chart.on('datazoom', drawLabels);
    const range = () => {
      const zoom = (chart.getOption().dataZoom as { start: number; end: number }[])[0];
      return [zoom.start, zoom.end];
    };
    const zoom = (start: number, finish: number) => chart.dispatchAction({ type: 'dataZoom', dataZoomId: 'report-time', start, end: finish });
    const position = (event: MouseEvent) => {
      const bounds = node.getBoundingClientRect();
      return [event.clientX - bounds.left, event.clientY - bounds.top];
    };
    let drag: { x: number; start: number; end: number; button: number } | undefined;
    const down = (event: PointerEvent) => {
      const [x, y] = position(event);
      if (![0, 2].includes(event.button) || !chart.containPixel({ gridIndex: 0 }, [x, y])) return;
      const [start, finish] = range();
      drag = { x, start, end: finish, button: event.button };
      node.setPointerCapture(event.pointerId);
      event.preventDefault();
    };
    const move = (event: PointerEvent) => {
      if (!drag) return;
      const [x] = position(event);
      if (drag.button === 0) setSelection({ left: Math.min(drag.x, x), width: Math.abs(x - drag.x) });
      else {
        const span = drag.end - drag.start;
        const start = Math.max(0, Math.min(100 - span, drag.start - (x - drag.x) / Math.max(1, node.clientWidth - 120) * span));
        zoom(start, start + span);
      }
    };
    const up = (event: PointerEvent) => {
      if (!drag) return;
      const [x] = position(event);
      if (drag.button === 0 && Math.abs(x - drag.x) > 5) {
        const toPercent = (pixel: number) => Math.max(0, Math.min(100,
          Number(chart.convertFromPixel({ xAxisIndex: 0 }, pixel)) / end * 100));
        const selected = [toPercent(drag.x), toPercent(x)].sort((a, b) => a - b);
        if (selected[1] - selected[0] > 0.001) zoom(selected[0], selected[1]);
      }
      drag = undefined;
      setSelection(undefined);
      if (node.hasPointerCapture(event.pointerId)) node.releasePointerCapture(event.pointerId);
    };
    const wheel = (event: WheelEvent) => {
      const [x, y] = position(event);
      if (!chart.containPixel({ gridIndex: 0 }, [x, y])) return;
      event.preventDefault();
      const [start, finish] = range();
      const span = finish - start;
      const anchor = Math.max(0, Math.min(1, (x - 60) / Math.max(1, node.clientWidth - 120)));
      const delta = event.deltaY * (event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? 100 : 1);
      const nextSpan = Math.max(0.001, Math.min(100, span * Math.exp(Math.max(-0.35, Math.min(0.35, delta * 0.002)))));
      const nextStart = Math.max(0, Math.min(100 - nextSpan, start + (span - nextSpan) * anchor));
      zoom(nextStart, nextStart + nextSpan);
    };
    const reset = () => zoom(0, 100);
    const context = (event: MouseEvent) => event.preventDefault();
    const cancel = () => { drag = undefined; setSelection(undefined); };
    node.addEventListener('pointerdown', down);
    node.addEventListener('pointermove', move);
    node.addEventListener('pointerup', up);
    node.addEventListener('pointercancel', cancel);
    node.addEventListener('wheel', wheel, { passive: false });
    node.addEventListener('dblclick', reset);
    node.addEventListener('contextmenu', context);
    const observer = new ResizeObserver(() => { chart.resize(); drawLabels(); });
    observer.observe(node);
    return () => {
      observer.disconnect();
      node.removeEventListener('pointerdown', down); node.removeEventListener('pointermove', move);
      node.removeEventListener('pointerup', up); node.removeEventListener('pointercancel', cancel);
      node.removeEventListener('wheel', wheel); node.removeEventListener('dblclick', reset); node.removeEventListener('contextmenu', context);
      chart.dispose();
    };
  }, [test]);
  return <div className="anomaly-report-plot" role="img" aria-label={`${test.test_name} signal and anomaly regions`}>
    <div ref={host} className="anomaly-report-canvas" />
    {selection && <div className="anomaly-report-selection" style={{ left: selection.left, width: selection.width }} />}
  </div>;
}
