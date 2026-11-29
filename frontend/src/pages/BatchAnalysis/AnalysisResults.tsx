import { Alert, Button, Select, Spin, Table, Tag } from 'antd';
import { useEffect, useState } from 'react';
import { type AnalysisDetail, analyses, type WindowDecision, type WindowResult, type WindowSeverity } from '@/services/analyses';

const analysisStatus = { running: 'Running', succeeded: 'Completed', failed: 'Failed' };
const number = (value: number) => value.toString();
const time = (value: number) => Number(value.toPrecision(12)).toString();

export default function AnalysisResults({ id, canViewWindows }: {
  id: string;
  canViewWindows: boolean;
}) {
  const [detail, setDetail] = useState<AnalysisDetail>();
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const [retry, setRetry] = useState(0);
  const [page, setPage] = useState(1);
  const [decision, setDecision] = useState<WindowDecision>();
  const [rows, setRows] = useState<WindowResult[]>([]);
  const [total, setTotal] = useState(0);
  const [windowsLoading, setWindowsLoading] = useState(false);
  const [windowsError, setWindowsError] = useState<string>();
  const [windowsRetry, setWindowsRetry] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(undefined);
    setDetail(undefined);
    analyses.detail(id, controller.signal).then((result) => {
      if (!controller.signal.aborted) setDetail(result);
    }).catch((failure) => {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Could not load this analysis.');
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [id, retry]);

  const completed = detail?.status === 'succeeded';
  useEffect(() => {
    const controller = new AbortController();
    setRows([]);
    setWindowsError(undefined);
    if (!completed || !canViewWindows) return () => controller.abort();
    setWindowsLoading(true);
    analyses.windows(id, page, decision, controller.signal).then((result) => {
      if (controller.signal.aborted) return;
      setRows(result.results);
      setTotal(result.count);
    }).catch((failure) => {
      if (!controller.signal.aborted) setWindowsError(failure instanceof Error ? failure.message : 'Could not load window results.');
    }).finally(() => { if (!controller.signal.aborted) setWindowsLoading(false); });
    return () => controller.abort();
  }, [id, detail, completed, page, decision, canViewWindows, windowsRetry]);

  if (loading) return <div className="analysis-loading"><Spin aria-label="Loading analysis" /></div>;
  if (error) return <Alert type="error" showIcon title={error} action={<Button size="small" onClick={() => setRetry((value) => value + 1)}>Retry</Button>} />;
  if (!detail) return null;
  return <section className="analysis-results" aria-label="Analysis results">
    <div className="analysis-result-heading">
      <strong>{detail.section_name} · {detail.config_name}</strong>
      <Tag color={detail.status === 'failed' ? 'error' : detail.status === 'running' ? 'processing' : 'success'}>
        {analysisStatus[detail.status]}
      </Tag>
    </div>
    <div className="analysis-model">
      {detail.settings_snapshot.model.algorithm_key.replaceAll('_', ' ').toUpperCase()} v{detail.settings_snapshot.model.version}
      {' · '}{detail.settings_snapshot.inputs.map((input) => input.signal_name).join(', ')}
    </div>
    {detail.status === 'failed' && <Alert type="error" showIcon title={detail.error_message || 'Analysis failed.'} />}
    {completed && <>
      <div className="analysis-summary">
        <span>Windows <strong>{detail.window_count}</strong></span>
        <span>Anomalies <strong className={detail.anomaly_count > 0 ? 'has-anomalies' : undefined}>{detail.anomaly_count}</strong></span>
        <span>Threshold 1 <strong>{number(detail.threshold)}</strong></span>
        {detail.critical_threshold != null && <span>Threshold 2 <strong>{number(detail.critical_threshold)}</strong></span>}
      </div>
      {canViewWindows && <>
        <Select<WindowDecision | 'all'> aria-label="Window filter" className="analysis-window-filter" size="small" value={decision ?? 'all'}
          options={[{ value: 'all', label: 'All windows' }, { value: 'anomaly', label: 'Anomalies only' }, { value: 'normal', label: 'Normal only' }]}
          onChange={(value) => { setDecision(value === 'all' ? undefined : value); setPage(1); }} />
        {windowsError && <Alert type="error" showIcon title={windowsError}
          action={<Button size="small" onClick={() => setWindowsRetry((value) => value + 1)}>Retry</Button>} />}
        <Table<WindowResult> size="small" rowKey="id" dataSource={rows} loading={windowsLoading}
          scroll={{ x: 480 }} locale={{ emptyText: 'No matching windows' }}
          pagination={{ current: page, pageSize: 20, total, disabled: windowsLoading, showSizeChanger: false, hideOnSinglePage: true, onChange: setPage }}
          columns={[
            { title: 'Start (s)', dataIndex: 'start_time_s', render: time },
            { title: 'End (s)', dataIndex: 'end_time_s', render: time },
            { title: 'Score', dataIndex: 'score', render: number },
            { title: 'Result', render: (_, window: WindowResult) => {
              const severity: WindowSeverity = window.severity ?? window.status;
              return <Tag color={severity === 'normal' ? 'success' : severity === 'warning' ? 'warning' : 'error'}>
                {{ normal: 'Normal', warning: 'Warning', critical: 'Critical', anomaly: 'Anomaly' }[severity]}
              </Tag>;
            } },
          ]} />
      </>}
    </>}
  </section>;
}
