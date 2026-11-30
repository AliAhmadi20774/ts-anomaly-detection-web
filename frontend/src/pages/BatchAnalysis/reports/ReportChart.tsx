import { Alert, Button, Spin } from 'antd';
import { lazy, type ReactNode, Suspense, useEffect, useMemo, useState } from 'react';
import type { ReportTest } from '@/services/batchAnalyses';
import type { SignalTraceData } from '@/services/testRuns';
import type { SignalSection } from '@/components/SignalChart';
import '@/components/SignalChart/style.css';

const SignalChart = lazy(() => import('@/components/SignalChart'));

export default function ReportChart({ test, getSignals, testSelector }: {
  test: ReportTest;
  getSignals: (id: string, signalIds?: string[]) => Promise<SignalTraceData[]>;
  testSelector: ReactNode;
}) {
  const hasSignals = test.signals.some((signal) => signal.points.length > 0);
  const [signals, setSignals] = useState<SignalTraceData[]>();
  const [error, setError] = useState<string>();
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    setSignals(undefined);
    setError(undefined);
    if (hasSignals && test.test_run) getSignals(test.test_run, test.signals.flatMap((signal) => signal.trace_id ? [signal.trace_id] : [])).then((result) => {
      if (active) setSignals(result.map((signal) => ({
        ...signal, name: test.signals.find((input) => input.trace_id === signal.id)!.name,
      })));
    }).catch((failure) => {
      if (active) setError(failure instanceof Error ? failure.message : 'Could not load signals.');
    });
    return () => { active = false; };
  }, [test.test_run, test.signals, hasSignals, getSignals, retry]);
  const sections = useMemo<SignalSection[]>(() => test.sections
    .filter((section) => section.window_count > 0 && section.start_time_s !== null && section.end_time_s !== null)
    .map((section) => ({ id: section.id, name: section.name, startTime: section.start_time_s!,
      endTime: section.end_time_s!, anomalyRanges: section.anomaly_ranges,
      warningRanges: section.warning_ranges, criticalRanges: section.critical_ranges ?? undefined })), [test.sections]);

  const missing = test.sections.some((section) => section.status === 'missing_test');
  const noModel = test.sections.some((section) => section.status === 'unconfigured');
  const message = !hasSignals ? <div className="serial-analysis-no-data" role="status">
    <h2>{test.test_name} - {missing ? 'Missing Test' : 'Not evaluated'}</h2>
    <p>{missing ? 'This test is missing. Model evaluation was not performed.'
      : noModel ? 'No model is configured for this test. Model evaluation was not performed.'
        : 'No data is available for this test. Model evaluation was not performed.'}</p>
  </div> : error ? <Alert type="error" showIcon title={error}
    action={<Button onClick={() => setRetry((value) => value + 1)}>Retry</Button>} />
    : !signals ? <Spin aria-label="Loading signals" /> : null;
  const placeholder = <div className="signal-workspace"><div className="signal-legend">{testSelector}</div>
    <div className="signal-workspace-message">{message ?? <Spin aria-label="Loading chart" />}</div></div>;

  return <div className="anomaly-report-plot" role="region" aria-label={`${test.test_name} signal and anomaly regions`}>
    {message ? placeholder : <Suspense fallback={placeholder}>
      <SignalChart signals={signals!} sampleRate={test.sample_rate_hz ?? 0} testName={test.test_name}
        testSelector={testSelector} sections={sections} />
    </Suspense>}
  </div>;
}
