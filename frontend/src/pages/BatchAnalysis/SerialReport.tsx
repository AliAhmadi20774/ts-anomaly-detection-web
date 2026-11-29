import { ArrowLeftOutlined } from '@ant-design/icons';
import { history, useLocation, useModel, useParams } from '@umijs/max';
import { Alert, Button, Spin } from 'antd';
import { useEffect, useState } from 'react';
import { hasPermission } from '@/services/auth';
import { batchAnalyses, type SerialReport as Report } from '@/services/batchAnalyses';
import ReportChart from './ReportChart';
import useTestData from '../SerialDetail/useTestData';
import './index.css';

export default function SerialReportPage() {
  const { batchId, jobId, deviceId } = useParams<{ batchId: string; jobId: string; deviceId: string }>();
  const { initialState } = useModel('@@initialState');
  const user = initialState?.currentUser;
  const location = useLocation();
  const requestedTest = new URLSearchParams(location.search).get('test');
  const canView = ['devices.view_measurementbatch', 'algorithms.view_batchanalysisrun', 'algorithms.view_batchanalysistask',
    'algorithms.view_analysisrun', 'algorithms.view_windowresult', 'devices.view_testrun', 'devices.view_signaltrace']
    .every((permission) => hasPermission(user, permission));
  const { getSignals } = useTestData(deviceId, canView);
  const [report, setReport] = useState<Report>();
  const [selected, setSelected] = useState<string>();
  const [error, setError] = useState<string>();
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    if (!user) { history.replace(`/user/login?redirect=${encodeURIComponent(location.pathname + location.search)}`); return; }
    if (!canView || !jobId || !deviceId) return;
    const controller = new AbortController();
    setReport(undefined);
    setError(undefined);
    batchAnalyses.detail(jobId, controller.signal).then((job) => {
      if (job.batch !== batchId) throw new Error('This report does not belong to the selected batch.');
      return batchAnalyses.report(jobId, deviceId, controller.signal);
    }).then((result) => {
      if (controller.signal.aborted) return;
      setReport(result);
      const initial = result.tests.find((test) => test.test_id === requestedTest) ?? result.tests[0];
      setSelected(initial?.test_run ?? initial?.test_id);
    }).catch((failure) => { if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Could not load this report.'); });
    return () => controller.abort();
  }, [batchId, jobId, deviceId, user, canView, requestedTest, retry]);
  const test = report?.tests.find((item) => (item.test_run ?? item.test_id) === selected);
  const unavailable = test?.sections.filter((section) => section.decision === 'unassessed') ?? [];
  const missing = unavailable.some((section) => section.status === 'missing_test');
  return <main className="serial-analysis-report" aria-label="Batch anomaly report">
    <header className="serial-analysis-report-header">
      <Button icon={<ArrowLeftOutlined />} aria-label="Back to dashboard" onClick={() => history.push(`/serial-batches/${batchId}/analysis`)} />
      <div><h1>Batch Anomaly Report</h1>{report && <p>Serial Number: {report.serial_number} | Device: {report.device_type_name}</p>}</div>
    </header>
    <div className="serial-analysis-report-content">
      {!canView ? <Alert type="error" showIcon title="You do not have access to this report." />
        : error ? <Alert type="error" showIcon title={error} action={<Button onClick={() => setRetry((value) => value + 1)}>Retry</Button>} />
          : !report ? <Spin aria-label="Loading serial report" /> : <>
            <nav className="serial-analysis-report-tabs" role="tablist" aria-label="Tests">
              {report.tests.map((item) => <button type="button" role="tab" aria-selected={selected === (item.test_run ?? item.test_id)}
                key={item.test_run ?? item.test_id} onClick={() => setSelected(item.test_run ?? item.test_id)}>{item.test_name}</button>)}
            </nav>
            {test && <section role="tabpanel" aria-label={test.test_name}>
              {test.signals.some((signal) => signal.points.length > 0) ? <>
                {unavailable.length > 0 && <Alert type="warning" showIcon title="Some sections were not evaluated. The plot includes saved results only." />}
                <ReportChart key={test.test_run ?? test.test_id} test={test} getSignals={getSignals} />
              </> : <div className="serial-analysis-no-data" role="status"><h2>{test.test_name} — {missing ? 'Missing Test' : 'Not evaluated'}</h2>
                <p>{missing ? 'This test is missing. Model evaluation was not performed.'
                  : unavailable.some((section) => section.status === 'unconfigured') ? 'No model is configured for this test. Model evaluation was not performed.'
                    : 'No data is available for this test. Model evaluation was not performed.'}</p></div>}
            </section>}
          </>}
    </div>
  </main>;
}
