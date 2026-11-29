import { ExperimentOutlined, ReloadOutlined } from '@ant-design/icons';
import { Alert, Button, Drawer, Empty, Pagination, Select, Spin } from 'antd';
import { useEffect, useRef, useState } from 'react';
import { type AnalysisConfig, type AnalysisRun, analyses } from '@/services/analyses';
import { type CurrentUser, hasPermission } from '@/services/auth';
import { ApiError } from '@/services/client';
import type { Page } from '@/services/definitions';
import type { BatchTestRun } from '@/services/measurementBatches';
import { formatTehranDateTime } from '@/utils/dateTime';
import AnalysisResults, { analysisStatus } from './AnalysisResults';
import './AnomalyAnalysis.css';

function AnalysisWorkspace({ test, canRun, canViewWindows, onBusyChange }: {
  test: BatchTestRun;
  canRun: boolean;
  canViewWindows: boolean;
  onBusyChange: (busy: boolean) => void;
}) {
  const [configs, setConfigs] = useState<AnalysisConfig[]>([]);
  const [configId, setConfigId] = useState<string>();
  const [configsLoading, setConfigsLoading] = useState(canRun);
  const [configsError, setConfigsError] = useState<string>();
  const [configsRetry, setConfigsRetry] = useState(0);
  const [history, setHistory] = useState<Page<AnalysisRun>>();
  const [historyPage, setHistoryPage] = useState(1);
  const [historyLoading, setHistoryLoading] = useState(true);
  const [historyError, setHistoryError] = useState<string>();
  const [selectedId, setSelectedId] = useState<string>();
  const [refresh, setRefresh] = useState(0);
  const [running, setRunning] = useState(false);
  const [runError, setRunError] = useState<string>();
  const mutationLock = useRef(false);
  const mounted = useRef(true);
  useEffect(() => {
    mounted.current = true;
    return () => { mounted.current = false; };
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    if (!canRun) return () => controller.abort();
    setConfigsLoading(true);
    setConfigsError(undefined);
    const load = async () => {
      const items: AnalysisConfig[] = [];
      let page = 1;
      while (!controller.signal.aborted) {
        const result = await analyses.configs(test.test, page, controller.signal);
        items.push(...result.results);
        if (!result.next) break;
        page += 1;
      }
      if (controller.signal.aborted) return;
      setConfigs(items);
      setConfigId((current) => items.some((item) => item.id === current) ? current : items[0]?.id);
    };
    load().catch((failure) => {
      if (!controller.signal.aborted) setConfigsError(failure instanceof Error ? failure.message : 'Could not load analysis configurations.');
    }).finally(() => { if (!controller.signal.aborted) setConfigsLoading(false); });
    return () => controller.abort();
  }, [test.test, canRun, configsRetry]);

  useEffect(() => {
    const controller = new AbortController();
    setHistoryLoading(true);
    setHistoryError(undefined);
    analyses.history(test.id, historyPage, controller.signal).then((result) => {
      if (controller.signal.aborted) return;
      setHistory(result);
      setSelectedId((current) => current ?? result.results[0]?.id);
    }).catch((failure) => {
      if (!controller.signal.aborted) setHistoryError(failure instanceof Error ? failure.message : 'Could not load analysis history.');
    }).finally(() => { if (!controller.signal.aborted) setHistoryLoading(false); });
    return () => controller.abort();
  }, [test.id, historyPage, refresh]);

  const run = async () => {
    if (!configId || mutationLock.current) return;
    mutationLock.current = true;
    setRunning(true);
    setRunError(undefined);
    onBusyChange(true);
    try {
      const result = await analyses.run(test.id, configId);
      if (mounted.current) setSelectedId(result.id);
    } catch (failure) {
      if (!mounted.current) return;
      const details = failure instanceof ApiError && failure.details && typeof failure.details === 'object'
        ? failure.details as Record<string, unknown> : undefined;
      if (typeof details?.analysis_id === 'string') setSelectedId(details.analysis_id);
      else {
        const message = failure instanceof Error ? failure.message : 'Could not run this analysis.';
        setRunError(failure instanceof ApiError && (failure.status === 0 || failure.status >= 502)
          ? `${message} Refresh history to check the outcome before running again.` : message);
      }
    } finally {
      mutationLock.current = false;
      if (mounted.current) {
        setRunning(false);
        onBusyChange(false);
        setHistoryPage(1);
        setRefresh((value) => value + 1);
      }
    }
  };

  const historyOptions = history?.results.map((item) => ({ value: item.id,
    label: `${item.section_name} · ${formatTehranDateTime(item.started_at)} · ${analysisStatus[item.status]}` })) ?? [];
  if (selectedId && !historyOptions.some((item) => item.value === selectedId)) {
    historyOptions.unshift({ value: selectedId, label: 'Selected analysis' });
  }

  return <div className="analysis-workspace">
    {canRun && <div className="analysis-run-controls">
      {configsError ? <Alert type="error" showIcon title={configsError}
        action={<Button size="small" onClick={() => setConfigsRetry((value) => value + 1)}>Retry</Button>} />
        : !configsLoading && configs.length === 0 ? <Empty image={Empty.PRESENTED_IMAGE_SIMPLE} description="No analysis configuration for this test" />
          : <>
            <Select aria-label="Analysis configuration" placeholder="Select a configuration" value={configId}
              className="analysis-selector" loading={configsLoading} disabled={running || configsLoading}
              options={configs.map((config) => ({ value: config.id,
                label: `${config.section_name} · ${config.name} · ${config.algorithm_name} v${config.model_version_number}` }))}
              onChange={setConfigId} />
            <Button aria-label="Run analysis" aria-busy={running} type="primary" icon={<ExperimentOutlined aria-hidden="true" />} loading={running}
              disabled={running || !configId || configsLoading} onClick={() => void run()}>Run analysis</Button>
          </>}
    </div>}
    {runError && <Alert type="error" showIcon title={runError} />}
    <div className="analysis-history-controls">
      <Select aria-label="Analysis history" className="analysis-selector" value={selectedId}
        loading={historyLoading} disabled={running || historyLoading || !history?.results.length}
        placeholder="No saved analyses" onChange={(id) => { setSelectedId(id); setRunError(undefined); }}
        options={historyOptions} />
      <Button aria-label="Refresh analysis history" icon={<ReloadOutlined />} disabled={running} loading={historyLoading}
        onClick={() => setRefresh((value) => value + 1)} />
    </div>
    {historyError && <Alert type="error" showIcon title={historyError} />}
    <Pagination size="small" simple current={historyPage} pageSize={50} total={history?.count ?? 0} hideOnSinglePage
      onChange={(page) => { setHistoryPage(page); setSelectedId(undefined); }} disabled={running} />
    {selectedId ? <AnalysisResults key={selectedId} id={selectedId} refresh={refresh} canViewWindows={canViewWindows} />
      : historyLoading && <div className="analysis-loading"><Spin aria-label="Loading analysis history" /></div>}
  </div>;
}

export default function AnomalyAnalysis({ test, user }: { test: BatchTestRun; user?: CurrentUser }) {
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const canView = hasPermission(user, 'algorithms.view_analysisrun');
  const canRun = ['algorithms.add_analysisrun', 'algorithms.view_sectionmodelconfig', 'devices.view_testrun']
    .every((permission) => hasPermission(user, permission));
  if (!canView) return null;
  return <>
    <Button icon={<ExperimentOutlined aria-hidden="true" />} onClick={() => setOpen(true)}>Anomaly detection</Button>
    <Drawer title={`Anomaly detection · ${test.test_name}`} size="large" open={open} destroyOnHidden
      closable={!busy} keyboard={!busy} mask={{ closable: !busy }} onClose={() => { if (!busy) setOpen(false); }}>
      {open && <AnalysisWorkspace test={test} canRun={canRun}
        canViewWindows={hasPermission(user, 'algorithms.view_windowresult')} onBusyChange={setBusy} />}
    </Drawer>
  </>;
}
