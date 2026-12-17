import { Tooltip } from 'antd';
import { useLayoutEffect, useMemo, useRef, useState } from 'react';
import type { SignalSection } from './index';

const seconds = (value: number) => Number(value.toPrecision(8)).toString();
const labelGap = 10;
const maxLabelWidth = 160;

export default function SectionTimeline({ sections, start, end, left, right }: {
  sections: SignalSection[];
  start: number;
  end: number;
  left: number;
  right: number;
}) {
  const timeline = useRef<HTMLElement>(null);
  const [size, setSize] = useState({ width: 0, font: '' });
  useLayoutEffect(() => {
    const element = timeline.current;
    if (!element) return;
    const measure = () => {
      const width = element.getBoundingClientRect().width;
      const font = getComputedStyle(element).font;
      setSize((current) => current.width === width && current.font === font ? current : { width, font });
    };
    measure();
    const observer = new ResizeObserver(measure);
    observer.observe(element);
    return () => observer.disconnect();
  }, []);

  const labelWidths = useMemo(() => {
    if (!size.font) return new Map<string, number>();
    const context = document.createElement('canvas').getContext('2d');
    if (context) context.font = size.font;
    return new Map(sections.map((section) => [
      section.id, context ? Math.ceil(context.measureText(section.name).width) + 1 : maxLabelWidth,
    ]));
  }, [sections, size.font]);
  const rows = useMemo(() => {
    if (size.width <= 0 || end <= start) return [];
    const pixel = (time: number) => (time - start) / (end - start) * size.width;
    const bars = sections.flatMap((section) => {
      const visibleStart = Math.max(start, section.startTime);
      const visibleEnd = Math.min(end, section.endTime);
      if (visibleEnd <= visibleStart) return [];
      const rangeStart = pixel(visibleStart);
      const rangeEnd = pixel(visibleEnd);
      const labelWidth = Math.min(size.width, maxLabelWidth, labelWidths.get(section.id) ?? maxLabelWidth);
      const labelStart = Math.min(rangeStart, size.width - labelWidth);
      return [{
        section, rangeStart, rangeEnd, labelStart, labelWidth,
        left: labelStart, right: Math.max(rangeEnd, labelStart + labelWidth),
      }];
    }).sort((first, second) => first.rangeStart - second.rangeStart || second.rangeEnd - first.rangeEnd);
    const packed: (typeof bars)[] = [];
    for (const bar of bars) {
      const row = packed.find((candidate) => candidate.every((other) =>
        bar.left >= other.right && bar.labelStart >= other.labelStart + other.labelWidth + labelGap,
      ));
      if (row) row.push(bar);
      else packed.push([bar]);
    }
    return packed;
  }, [sections, start, end, size.width, labelWidths]);

  return <section ref={timeline} className="signal-section-timeline" aria-label="Section timeline" style={{ marginLeft: left, marginRight: right }}>
    {rows.map((row) => <div key={row[0].section.id} className="signal-section-row">
      {row.map(({ section, rangeStart, rangeEnd, labelStart, labelWidth, left: barLeft, right: barRight }) => {
        const time = `${seconds(section.startTime)}–${seconds(section.endTime)} s`;
        return <Tooltip key={section.id} title={<>{section.name}<br />{time}</>} trigger={['hover', 'focus', 'click']}
          getPopupContainer={(trigger) => trigger.closest<HTMLElement>('.signal-workspace') ?? trigger.ownerDocument.body}>
          <button type="button" className="signal-section-bar" aria-label={`${section.name} · ${time}`}
            style={{ left: barLeft, width: barRight - barLeft }}>
            <span className="signal-section-label" style={{ left: labelStart - barLeft, width: labelWidth }}>{section.name}</span>
            <span className="signal-section-range" style={{ left: rangeStart - barLeft, width: rangeEnd - rangeStart }} />
          </button>
        </Tooltip>;
      })}
    </div>)}
  </section>;
}
