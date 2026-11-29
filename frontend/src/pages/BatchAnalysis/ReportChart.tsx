import { Alert, Button, Spin } from 'antd';
import { lazy, Suspense, useEffect, useMemo, useState } from 'react';
import type { ReportTest } from '@/services/batchAnalyses';
import type { SignalTraceData } from '@/services/testRuns';
import type { SignalSection } from '../SerialDetail/SignalGraphs';
import '../SerialDetail/SignalGraphs.css';

const SignalGraphs = lazy(() => import('../SerialDetail/SignalGraphs'));

export default function ReportChart({ test, getSignals }: {
  test: ReportTest;
  getSignals: (id: string) => Promise<SignalTraceData[]>;
}) {
  const [signals, setSignals] = useState<SignalTraceData[]>();
  const [error, setError] = useState<string>();
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    let active = true;
    setSignals(undefined);
    setError(undefined);
    if (test.test_run) getSignals(test.test_run).then((result) => {
      if (active) setSignals(result);
    }).catch((failure) => {
      if (active) setError(failure instanceof Error ? failure.message : 'Could not load signals.');
    });
    return () => { active = false; };
  }, [test.test_run, getSignals, retry]);
  const sections = useMemo<SignalSection[]>(() => test.sections
    .filter((section) => section.window_count > 0 && section.start_time_s !== null && section.end_time_s !== null)
    .map((section) => ({ id: section.id, name: section.name, startTime: section.start_time_s!,
      endTime: section.end_time_s!, anomalyRanges: section.anomaly_ranges })), [test.sections]);

  return <div className="anomaly-report-plot" role="region" aria-label={`${test.test_name} signal and anomaly regions`}>
    {error ? <div className="signal-workspace-message"><Alert type="error" showIcon title={error}
      action={<Button onClick={() => setRetry((value) => value + 1)}>Retry</Button>} /></div>
      : !signals ? <div className="signal-workspace-message"><Spin aria-label="Loading signals" /></div>
        : <Suspense fallback={<div className="signal-workspace-message"><Spin aria-label="Loading chart" /></div>}>
          <SignalGraphs signals={signals} sampleRate={test.sample_rate_hz ?? 0} testName={test.test_name} sections={sections} />
        </Suspense>}
  </div>;
}
