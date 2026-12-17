import { ArrowLeftOutlined } from '@ant-design/icons';
import { history, useLocation, useModel, useParams } from '@umijs/max';
import { Alert, Button, Spin } from 'antd';
import { useEffect, useState } from 'react';
import { hasPermission } from '@/services/auth';
import { analysisJobs, type SerialReport as Report } from '@/services/analysisJobs';
import ReportChart from './ReportChart';
import SerialPdfButton from './SerialPdfButton';
import useTestData from '@/hooks/useTestData';
import TestSelector from '@/components/SignalChart/TestSelector';
import '../index.css';

export default function SerialReportPage() {
  const { batchId, jobId, deviceId } = useParams<{ batchId: string; jobId: string; deviceId: string }>();
  const { initialState } = useModel('@@initialState');
  const user = initialState?.currentUser;
  const location = useLocation();
  const requestedTest = new URLSearchParams(location.search).get('test');
  const canView = ['devices.view_measurementbatch', 'algorithms.view_analysisjob', 'algorithms.view_analysisjobtask',
    'algorithms.view_analysisrun', 'algorithms.view_windowresult', 'devices.view_testrun', 'devices.view_signaltrace']
    .every((permission) => hasPermission(user, permission));
  const { getDetail, getSignals } = useTestData(deviceId, canView);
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
    analysisJobs.detail(jobId, controller.signal).then((job) => {
      if (job.batch !== batchId) throw new Error('This report does not belong to the selected batch.');
      return analysisJobs.report(jobId, deviceId, controller.signal);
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
  const testSelector = <TestSelector tests={(report?.tests ?? []).map((item) => ({
    id: item.test_run ?? item.test_id, name: item.test_name,
    anomalous: item.sections.some((section) => section.decision === 'anomaly'),
  }))}
    value={selected ?? ''} onChange={setSelected} />;
  return <main className="serial-analysis-report" aria-label="Batch anomaly report">
    <header className="serial-analysis-report-header">
      <Button icon={<ArrowLeftOutlined />} aria-label="Back to dashboard" onClick={() => history.push(`/serial-batches/${batchId}/analysis`)} />
      <div><h1>Batch Anomaly Report</h1>{report && <p>Serial Number: {report.serial_number} | Device: {report.device_type_name}</p>}</div>
      {canView && report && jobId && deviceId && <div className="serial-analysis-report-export">
        <SerialPdfButton jobId={jobId} deviceId={deviceId} serialNumber={report.serial_number} />
      </div>}
    </header>
    <div className="serial-analysis-report-content">
      {!canView ? <Alert type="error" showIcon title="You do not have access to this report." />
        : error ? <Alert type="error" showIcon title={error} action={<Button onClick={() => setRetry((value) => value + 1)}>Retry</Button>} />
          : !report ? <Spin aria-label="Loading serial report" /> : <>
            {test && <section aria-label={test.test_name}>
              {unavailable.length > 0 && test.signals.length > 0 && <Alert type="warning" showIcon
                title="Some sections were not evaluated. Anomaly ranges are shown for evaluated sections." />}
              <ReportChart key={test.test_run ?? test.test_id} test={test}
                getDetail={getDetail} getSignals={getSignals} testSelector={testSelector} />
            </section>}
          </>}
    </div>
  </main>;
}
