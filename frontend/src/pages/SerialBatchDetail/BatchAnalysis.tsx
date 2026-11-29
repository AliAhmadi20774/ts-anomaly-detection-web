import { ExperimentOutlined, ReloadOutlined } from '@ant-design/icons';
import { useModel } from '@umijs/max';
import { Alert, Button, Drawer, Empty, Pagination, Select } from 'antd';
import { useCallback, useEffect, useRef, useState } from 'react';
import { type BatchAnalysisJob, batchAnalyses } from '@/services/batchAnalyses';
import { type CurrentUser, hasPermission } from '@/services/auth';
import { ApiError } from '@/services/client';
import type { Page } from '@/services/definitions';
import { formatTehranDateTime } from '@/utils/dateTime';
import BatchJobResults, { batchStatus, isBatchActive } from './BatchJobResults';
import './BatchAnalysis.css';

function BatchWorkspace({ batchId, user }: { batchId: string; user: CurrentUser }) {
  const canRun = ['algorithms.add_batchanalysisrun', 'algorithms.view_batchanalysistask', 'algorithms.add_analysisrun',
    'algorithms.view_analysisrun', 'algorithms.view_sectionmodelconfig', 'devices.view_testrun'].every((permission) => hasPermission(user, permission));
  const [tests, setTests] = useState<{ id: string; name: string }[]>([]);
  const [testId, setTestId] = useState('all');
  const [optionsLoading, setOptionsLoading] = useState(canRun);
  const [optionsError, setOptionsError] = useState<string>();
  const [history, setHistory] = useState<Page<BatchAnalysisJob>>();
  const [historyPage, setHistoryPage] = useState(1);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState<string>();
  const [selectedId, setSelectedId] = useState<string>();
  const [currentJob, setCurrentJob] = useState<BatchAnalysisJob>();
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
    batchAnalyses.options(batchId, controller.signal).then((result) => {
      if (controller.signal.aborted) return;
      setTests(result.tests);
      setTestId((current) => current === 'all' || result.tests.some((test) => test.id === current) ? current : 'all');
    }).catch((failure) => {
      if (!controller.signal.aborted) setOptionsError(failure instanceof Error ? failure.message : 'Could not load test choices.');
    }).finally(() => { if (!controller.signal.aborted) setOptionsLoading(false); });
    return () => controller.abort();
  }, [batchId, canRun, refresh]);

  useEffect(() => {
    const controller = new AbortController();
    setHistoryLoading(true);
    setHistoryError(undefined);
    batchAnalyses.history(batchId, historyPage, controller.signal).then((result) => {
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
  const updateJob = useCallback((job: BatchAnalysisJob) => {
    setCurrentJob(job);
    setHistory((current) => current ? { ...current, results: current.results.map((item) => item.id === job.id ? job : item) } : current);
  }, []);
  const start = async () => {
    if (mutationLock.current || hasActiveJob) return;
    mutationLock.current = true;
    setStarting(true);
    setStartError(undefined);
    try {
      const result = await batchAnalyses.start(batchId, testId === 'all' ? null : testId);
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
    return { value: job.id, label: `${formatTehranDateTime(job.created_at)} · ${job.test_name || 'All tests'} · ${batchStatus[job.status]}` };
  }) ?? [];
  if (selectedId && !options.some((item) => item.value === selectedId)) options.unshift({ value: selectedId, label: 'Selected batch analysis' });

  return <div className="analysis-workspace">
    {canRun && <>
      {optionsError ? <Alert type="error" showIcon title={optionsError} action={<Button size="small" onClick={() => setRefresh((value) => value + 1)}>Retry</Button>} />
        : !optionsLoading && tests.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="No test definitions for this batch" />
          : <div className="batch-analysis-run-controls">
            <Select aria-label="Tests to analyze" className="analysis-selector" value={testId} loading={optionsLoading} disabled={starting || optionsLoading}
              options={[{ value: 'all', label: 'All tests' }, ...tests.map((test) => ({ value: test.id, label: test.name }))]} onChange={setTestId} />
            <Button aria-label="Run batch analysis" type="primary" icon={<ExperimentOutlined aria-hidden="true" />} loading={starting}
              disabled={starting || optionsLoading || historyLoading || Boolean(historyError) || Boolean(hasActiveJob)} onClick={() => void start()}>Run analysis</Button>
          </div>}
    </>}
    {startError && <Alert type="error" showIcon title={startError} />}
    <div className="analysis-history-controls">
      <Select aria-label="Batch analysis history" className="analysis-selector" value={selectedId} loading={historyLoading}
        disabled={starting || historyLoading || !history?.results.length} placeholder="No saved batch analyses" options={options}
        onChange={(id) => { setSelectedId(id); setCurrentJob(undefined); }} />
      <Button aria-label="Refresh batch history" icon={<ReloadOutlined />} loading={historyLoading} disabled={starting} onClick={() => setRefresh((value) => value + 1)} />
    </div>
    {historyError && <Alert type="error" showIcon title={historyError} />}
    <Pagination current={historyPage} pageSize={50} total={history?.count ?? 0} size="small" simple hideOnSinglePage
      onChange={(page) => { setHistoryPage(page); setSelectedId(undefined); setCurrentJob(undefined); }} />
    {selectedId && <BatchJobResults key={selectedId} id={selectedId} batchId={batchId} refresh={refresh} onUpdate={updateJob}
      canViewItems={hasPermission(user, 'algorithms.view_batchanalysistask')} canViewAnalysis={hasPermission(user, 'algorithms.view_analysisrun')}
      canViewWindows={hasPermission(user, 'algorithms.view_windowresult')} />}
  </div>;
}

export default function BatchAnalysis({ batchId }: { batchId: string }) {
  const { initialState } = useModel('@@initialState');
  const user = initialState?.currentUser;
  const [open, setOpen] = useState(false);
  if (!hasPermission(user, 'algorithms.view_batchanalysisrun')) return null;
  return <>
    <Button icon={<ExperimentOutlined aria-hidden="true" />} onClick={() => setOpen(true)}>Anomaly detection</Button>
    <Drawer title="Batch anomaly detection" size="min(1040px, 100vw)" open={open} destroyOnHidden onClose={() => setOpen(false)}>
      {open && user && <BatchWorkspace batchId={batchId} user={user} />}
    </Drawer>
  </>;
}
