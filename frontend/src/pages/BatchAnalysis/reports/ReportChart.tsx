import { Alert, Button, Spin } from 'antd';
import { lazy, type ReactNode, Suspense, useEffect, useMemo, useState } from 'react';
import type { ReportTest } from '@/services/analysisJobs';
import type { SignalTraceData, TestRunDetail } from '@/services/testRuns';
import type { SignalSection } from '@/components/SignalChart';
import '@/components/SignalChart/style.css';

const SignalChart = lazy(() => import('@/components/SignalChart'));

export default function ReportChart({ test, getDetail, getSignals, testSelector }: {
  test: ReportTest;
  getDetail: (id: string) => Promise<TestRunDetail>;
  getSignals: (id: string) => Promise<SignalTraceData[]>;
  testSelector: ReactNode;
}) {
  const hasAnalyzedSignals = test.signals.some((signal) => signal.points.length > 0);
  const modelInputs = useMemo(() => new Map(test.signals.flatMap(({ trace_id, name }) =>
    trace_id ? [[trace_id, name] as const] : [])), [test.signals]);
  const initialVisibleSignalIds = useMemo(() => new Set(modelInputs.keys()), [modelInputs]);
  const [plot, setPlot] = useState<{ signals: SignalTraceData[]; sampleRate: number }>();
  const [error, setError] = useState<string>();
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    setPlot(undefined);
    setError(undefined);
    if (test.test_run) {
      const rate = test.sample_rate_hz ?? getDetail(test.test_run).then((detail) => detail.sample_rate_hz);
      Promise.all([getSignals(test.test_run), rate]).then(([signals, sampleRate]) => {
        if (active) setPlot({ sampleRate: sampleRate ?? 0,
          signals: signals.map((signal) => ({ ...signal, name: modelInputs.get(signal.id) ?? signal.name })) });
      }).catch((failure) => {
        if (active) setError(failure instanceof Error ? failure.message : 'Could not load signals.');
      });
    }
    return () => { active = false; };
  }, [test.test_run, test.sample_rate_hz, modelInputs, getDetail, getSignals, retry]);
  const sections = useMemo<SignalSection[]>(() => test.sections
    .filter((section) => section.window_count > 0 && section.start_time_s !== null && section.end_time_s !== null)
    .map((section) => ({ id: section.id, name: section.name, startTime: section.start_time_s!,
      endTime: section.end_time_s!, anomalyRanges: section.anomaly_ranges,
      warningRanges: section.warning_ranges, criticalRanges: section.critical_ranges ?? undefined })), [test.sections]);

  const missing = test.sections.some((section) => section.status === 'missing_test');
  const noModel = test.sections.some((section) => section.status === 'unconfigured');
  const reason = missing ? 'This test is missing. Model evaluation was not performed.'
    : noModel ? 'No model is configured for this test. Model evaluation was not performed.'
      : 'No model results are available for this test.';
  const noData = <div className="serial-analysis-no-data" role="status">
    <h2>{test.test_name} - {missing ? 'Missing Test' : 'Not evaluated'}</h2>
    <p>{reason}</p>
  </div>;
  const message = error ? <Alert type="error" showIcon title={error}
    action={<Button onClick={() => setRetry((value) => value + 1)}>Retry</Button>} />
    : test.test_run && !plot ? <Spin aria-label="Loading signals" />
      : !plot?.signals.length ? noData : null;
  const placeholder = <div className="signal-workspace"><div className="signal-legend">{testSelector}</div>
    <div className="signal-workspace-message">{message ?? <Spin aria-label="Loading chart" />}</div></div>;

  return <>
    {!message && !hasAnalyzedSignals && <Alert type="info" showIcon role="status" title={reason} />}
    <section className="anomaly-report-plot" aria-label={`${test.test_name} signal and anomaly regions`}>
      {message || !plot ? placeholder : <Suspense fallback={placeholder}>
        <SignalChart signals={plot.signals} sampleRate={plot.sampleRate} testName={test.test_name}
          testSelector={testSelector} sections={sections} initialVisibleSignalIds={initialVisibleSignalIds} />
      </Suspense>}
    </section>
  </>;
}
