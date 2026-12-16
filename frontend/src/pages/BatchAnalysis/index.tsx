import { ArrowLeftOutlined, ExperimentOutlined, ReloadOutlined } from '@ant-design/icons';
import { history, useModel, useParams } from '@umijs/max';
import { Alert, Button, Checkbox, Empty, Pagination, Select, Spin } from 'antd';
import { useCallback, useEffect, useRef, useState } from 'react';
import { type AnalysisJob, type BatchTestChoice, analysisJobs, batchTestLabel, defaultBatchImageOptions } from '@/services/analysisJobs';
import { type CurrentUser, hasPermission } from '@/services/auth';
import { ApiError } from '@/services/client';
import type { Page } from '@/services/definitions';
import { formatTehranDateTime } from '@/utils/dateTime';
import { type MeasurementBatch, measurementBatches } from '@/services/measurementBatches';
import BatchJobResults, { batchStatus, isBatchActive } from './BatchJobResults';
import './results.css';
import './index.css';

function BatchWorkspace({ batchId, user }: { batchId: string; user: CurrentUser }) {
  const canRun = ['algorithms.add_analysisjob', 'algorithms.view_analysisjobtask', 'algorithms.add_analysisrun',
    'algorithms.view_analysisrun', 'algorithms.view_sectionmodelconfig', 'devices.view_testrun'].every((permission) => hasPermission(user, permission));
  const [tests, setTests] = useState<BatchTestChoice[]>([]);
  const [allTests, setAllTests] = useState(true);
  const [testIds, setTestIds] = useState<string[]>([]);
  const [images, setImages] = useState(defaultBatchImageOptions);
  const [optionsLoading, setOptionsLoading] = useState(canRun);
  const [optionsError, setOptionsError] = useState<string>();
  const [history, setHistory] = useState<Page<AnalysisJob>>();
  const [historyPage, setHistoryPage] = useState(1);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState<string>();
  const [selectedId, setSelectedId] = useState<string>();
  const [currentJob, setCurrentJob] = useState<AnalysisJob>();
  const [refresh, setRefresh] = useState(0);
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState<string>();
  const mutationLock = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    if (!canRun) return () => controller.abort();
    setOptionsLoading(true);
    setOptionsError(undefined);
    analysisJobs.options(batchId, controller.signal).then((result) => {
      if (controller.signal.aborted) return;
      setTests(result.tests);
      const available = new Set(result.tests.map((test) => test.id));
      setTestIds((current) => current.filter((id) => available.has(id)));
    }).catch((failure) => {
      if (!controller.signal.aborted) setOptionsError(failure instanceof Error ? failure.message : 'Could not load test choices.');
    }).finally(() => { if (!controller.signal.aborted) setOptionsLoading(false); });
    return () => controller.abort();
  }, [batchId, canRun, refresh]);

  useEffect(() => {
    const controller = new AbortController();
    setHistoryLoading(true);
    setHistoryError(undefined);
    analysisJobs.history(batchId, historyPage, controller.signal).then((result) => {
      if (controller.signal.aborted) return;
      setHistory(result);
      setSelectedId((current) => current ?? result.results[0]?.id);
    }).catch((failure) => {
      if (!controller.signal.aborted) setHistoryError(failure instanceof Error ? failure.message : 'Could not load batch history.');
    }).finally(() => { if (!controller.signal.aborted) setHistoryLoading(false); });
    return () => controller.abort();
  }, [batchId, historyPage, refresh]);

  const hasActiveJob = history?.results.some((item) => isBatchActive(currentJob?.id === item.id ? currentJob : item))
    || (currentJob && isBatchActive(currentJob));
  const selectedTestIds = allTests ? tests.map((test) => test.id) : testIds;
  const updateJob = useCallback((job: AnalysisJob) => {
    setCurrentJob(job);
    setHistory((current) => current ? { ...current, results: current.results.map((item) => item.id === job.id ? job : item) } : current);
  }, []);
  const start = async () => {
    if (mutationLock.current || hasActiveJob || !selectedTestIds.length) return;
    mutationLock.current = true;
    setStarting(true);
    setStartError(undefined);
    try {
      const result = await analysisJobs.start(batchId, selectedTestIds, images);
      if (mounted.current) { setSelectedId(result.id); setCurrentJob(result); }
    } catch (failure) {
      if (!mounted.current) return;
      const details = failure instanceof ApiError && failure.details && typeof failure.details === 'object' ? failure.details as Record<string, unknown> : undefined;
      if (typeof details?.job_id === 'string') setSelectedId(details.job_id);
      setStartError(failure instanceof Error ? `${failure.message} Refresh history before starting again.` : 'Could not start batch analysis.');
    } finally {
      mutationLock.current = false;
      if (mounted.current) { setStarting(false); setHistoryPage(1); setRefresh((value) => value + 1); }
    }
  };
  const options = history?.results.map((item) => {
    const job = currentJob?.id === item.id ? currentJob : item;
    return { value: job.id, label: `${formatTehranDateTime(job.created_at)} · ${batchTestLabel(job)} · ${batchStatus[job.status]}` };
  }) ?? [];
  if (selectedId && !options.some((item) => item.value === selectedId)) options.unshift({ value: selectedId, label: 'Selected batch analysis' });

  return <div className="analysis-workspace">
    {canRun && <>
      {optionsError ? <Alert type="error" showIcon title={optionsError} action={<Button size="small" onClick={() => setRefresh((value) => value + 1)}>Retry</Button>} />
        : !optionsLoading && tests.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="No test definitions for this batch" />
          : <div className="analysis-job-controls">
            <div className="batch-analysis-test-controls">
              <Checkbox checked={allTests} disabled={starting || optionsLoading || Boolean(hasActiveJob)}
                onChange={({ target }) => setAllTests(target.checked)}>All tests</Checkbox>
              {!allTests && <Select aria-label="Tests to analyze" className="analysis-selector" mode="multiple" maxTagCount={2}
                showSearch={{ optionFilterProp: 'label' }}
                placeholder="Select tests" value={testIds} loading={optionsLoading} disabled={starting || optionsLoading || Boolean(hasActiveJob)}
                options={tests.map((test) => ({ value: test.id, label: test.name }))} onChange={setTestIds} />}
            </div>
            <div className="batch-analysis-actions">
              <Checkbox checked={images.generate_images} disabled={starting || Boolean(hasActiveJob)}
                onChange={({ target }) => setImages({ ...images, generate_images: target.checked })}>Generate anomaly images</Checkbox>
              <Checkbox checked={images.generate_normal_images} disabled={starting || Boolean(hasActiveJob)}
                onChange={({ target }) => setImages({ ...images, generate_normal_images: target.checked })}>Generate normal images</Checkbox>
              <Button aria-label="Run batch analysis" type="primary" icon={<ExperimentOutlined aria-hidden="true" />} loading={starting}
                disabled={starting || optionsLoading || historyLoading || Boolean(historyError) || Boolean(hasActiveJob) || !selectedTestIds.length}
                onClick={() => void start()}>Run analysis</Button>
            </div>
          </div>}
    </>}
    <div className="analysis-history-controls">
      <Select aria-label="Batch analysis history" className="analysis-selector" value={selectedId} loading={historyLoading}
        virtual={false} classNames={{ popup: { root: 'batch-analysis-history-popup' } }}
        disabled={starting || historyLoading || !history?.results.length} placeholder="No saved batch analyses" options={options}
        onChange={(id) => { setSelectedId(id); setCurrentJob(undefined); }} />
      <Button aria-label="Refresh batch history" icon={<ReloadOutlined />} loading={historyLoading} disabled={starting} onClick={() => setRefresh((value) => value + 1)} />
    </div>
    {startError && <Alert type="error" showIcon title={startError} />}
    {historyError && <Alert type="error" showIcon title={historyError} />}
    <Pagination current={historyPage} pageSize={50} total={history?.count ?? 0} size="small" simple hideOnSinglePage
      onChange={(page) => { setHistoryPage(page); setSelectedId(undefined); setCurrentJob(undefined); }} />
    {selectedId && <BatchJobResults key={selectedId} id={selectedId} batchId={batchId} refresh={refresh} onUpdate={updateJob}
      canViewItems={hasPermission(user, 'algorithms.view_analysisjobtask')} canViewAnalysis={hasPermission(user, 'algorithms.view_analysisrun')}
      canViewWindows={hasPermission(user, 'algorithms.view_windowresult')}
      canViewReport={['algorithms.view_analysisrun', 'algorithms.view_windowresult', 'devices.view_testrun', 'devices.view_signaltrace']
        .every((permission) => hasPermission(user, permission))} />}
  </div>;
}

export default function BatchAnalysisPage() {
  const { batchId } = useParams<{ batchId: string }>();
  const { initialState } = useModel('@@initialState');
  const user = initialState?.currentUser;
  const canView = hasPermission(user, 'devices.view_measurementbatch') && hasPermission(user, 'algorithms.view_analysisjob');
  const [batch, setBatch] = useState<MeasurementBatch>();
  const [error, setError] = useState<string>();
  useEffect(() => {
    if (!user) { history.replace(`/user/login?redirect=${encodeURIComponent(history.location.pathname)}`); return; }
    if (!canView) return;
    let active = true;
    setBatch(undefined);
    setError(undefined);
    if (batchId) measurementBatches.detail(batchId).then((result) => { if (active) setBatch(result); })
      .catch((failure) => { if (active) setError(failure instanceof Error ? failure.message : 'Could not load this batch.'); });
    return () => { active = false; };
  }, [batchId, user, canView]);
  return <main className="batch-analysis-page" aria-label="Batch anomaly detection">
    <header className="batch-analysis-page-header">
      <Button aria-label="Back to batch" icon={<ArrowLeftOutlined />} onClick={() => history.push(`/serial-batches/${batchId}`)} />
      <div><h1>Batch Anomaly Dashboard</h1>{batch && <p>
        {[...new Set(batch.devices.map((device) => device.device_type_name))].join(', ')}
        {' · '}{batch.devices.length} serials{' · '}{formatTehranDateTime(batch.created_at)}
      </p>}</div>
    </header>
    {!canView ? <Alert type="error" showIcon title="You do not have access to batch analysis." />
      : error ? <Alert type="error" showIcon title={error} /> : !batch ? <Spin aria-label="Loading batch" />
      : user && batchId && <BatchWorkspace key={batchId} batchId={batchId} user={user} />}
  </main>;
}
