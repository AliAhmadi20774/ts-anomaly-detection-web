import { Link } from '@umijs/max';
import { Alert, Button, Input, Progress, Select, Spin, Table, Tabs, Tag } from 'antd';
import { type Key, useEffect, useState } from 'react';
import { type PlannedAnalysisTask, type AnalysisJob, analysisJobs, batchTestLabel, type BatchDecisionFilter } from '@/services/analysisJobs';
import type { Page } from '@/services/definitions';
import AnalysisResults from './AnalysisResults';
import BatchReport from './reports/BatchReport';

export const batchStatus = { queued: 'Queued', running: 'Running', completed: 'Completed', failed: 'Failed', interrupted: 'Interrupted' };
const itemStatus = { pending: 'Pending', running: 'Running', failed: 'Failed', missing_test: 'Missing test', unconfigured: 'No model', interrupted: 'Interrupted', succeeded: 'Not assessed' };
export const isBatchActive = (job: AnalysisJob) => job.status === 'queued' || job.status === 'running';

export default function BatchJobResults({ id, batchId, refresh, canViewItems, canViewAnalysis, canViewWindows, canViewReport, onUpdate }: {
  id: string; batchId: string; refresh: number; canViewItems: boolean; canViewAnalysis: boolean; canViewWindows: boolean;
  onUpdate: (job: AnalysisJob) => void;
  canViewReport: boolean;
}) {
  const [job, setJob] = useState<AnalysisJob>();
  const [error, setError] = useState<string>();
  const [retry, setRetry] = useState(0);
  const [activeTab, setActiveTab] = useState('report');
  const [itemsRetry, setItemsRetry] = useState(0);
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState('');
  const [decision, setDecision] = useState<BatchDecisionFilter>('needs_review');
  const [items, setItems] = useState<Page<PlannedAnalysisTask>>();
  const [loading, setLoading] = useState(false);
  const [itemsError, setItemsError] = useState<string>();
  const [expanded, setExpanded] = useState<Key[]>([]);
  const activeJob = job?.id === id ? job : undefined;
  const jobRunning = !!activeJob && isBatchActive(activeJob);
  const sectionsVisible = canViewItems && activeTab === 'sections';
  const sectionRevision = activeJob && `${activeJob.status}:${activeJob.completed_count}`;
  // Load the report before progress is known, without invalidating it as active progress arrives.
  const reportRevision = `${refresh}:${!activeJob || jobRunning ? 'active' : activeJob.status}`;

  useEffect(() => {
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;
    const poll = async () => {
      try {
        const result = await analysisJobs.detail(id, controller.signal);
        if (controller.signal.aborted) return;
        setJob(result);
        setError(undefined);
        onUpdate(result);
        if (isBatchActive(result)) timer = setTimeout(poll, 2000);
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Could not load batch analysis.');
      }
    };
    void poll();
    return () => { controller.abort(); clearTimeout(timer); };
  }, [id, refresh, retry, onUpdate]);

  useEffect(() => {
    if (!sectionsVisible) return;
    const controller = new AbortController();
    setLoading(true);
    setItemsError(undefined);
    analysisJobs.items(id, page, search, decision, controller.signal).then((result) => {
      if (!controller.signal.aborted) setItems(result);
    }).catch((failure) => {
      if (!controller.signal.aborted) setItemsError(failure instanceof Error ? failure.message : 'Could not load batch results.');
    }).finally(() => { if (!controller.signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [id, page, search, decision, sectionsVisible, sectionRevision, refresh, itemsRetry]);

  const resultTag = (item: PlannedAnalysisTask) => {
    if (item.decision === 'anomaly') return <Tag color="error">Anomaly</Tag>;
    if (item.decision === 'normal') return <Tag color="success">Normal</Tag>;
    const failed = item.status === 'failed' || item.status === 'interrupted';
    return <Tag color={failed ? 'error' : 'default'} title={item.error_message}>{itemStatus[item.status]}</Tag>;
  };

  return <section aria-label="Batch analysis results" className="batch-analysis-results">
    {error && <Alert type="error" showIcon title={error} action={<Button size="small" onClick={() => setRetry((value) => value + 1)}>Retry</Button>} />}
    {!job && !error && <Spin aria-label="Loading batch analysis" />}
    {job && <>
      <div className="batch-analysis-progress">
        <strong>{batchTestLabel(job)}</strong>
        <Tag color={isBatchActive(job) ? 'processing' : job.status === 'completed' ? 'default' : 'error'}>{batchStatus[job.status]}</Tag>
        <span>{job.completed_count} / {job.total_count}</span>
      </div>
      <Progress percent={job.total_count ? Math.round(job.completed_count / job.total_count * 100) : job.status === 'completed' ? 100 : 0}
        status={job.status === 'failed' || job.status === 'interrupted' ? 'exception' : isBatchActive(job) ? 'active' : 'normal'} showInfo={false} />
      <div className="batch-analysis-counts"><span>Failed {job.failed_count}</span><span>Not configured / missing {job.skipped_count}</span></div>
      {(job.status === 'failed' || job.status === 'interrupted') && <Alert type="warning" showIcon title="Execution stopped. Review the saved results before running again." />}
      {job.status === 'completed' && job.total_count === 0 && <Alert type="info" title="No tests were available for analysis." />}
    </>}
    {canViewItems && <Tabs activeKey={activeTab} onChange={setActiveTab} items={[
      { key: 'report', label: 'Report', children: <BatchReport id={id} batchId={batchId} canViewReport={canViewReport}
        visible={activeTab === 'report'} jobRunning={jobRunning} revision={reportRevision} /> },
      { key: 'sections', label: 'Sections', children: <>
      <div className="batch-analysis-filters">
        <Input aria-label="Search analysis serials" placeholder="Find a serial" allowClear value={search}
          onChange={(event) => { setSearch(event.target.value); setPage(1); setExpanded([]); }} />
        <Select aria-label="Batch result filter" value={decision}
          options={[{ value: 'needs_review', label: 'Needs review' }, { value: 'anomaly', label: 'Anomalies only' }, { value: 'unassessed', label: 'Not assessed' }]}
          onChange={(value) => { setDecision(value); setPage(1); setExpanded([]); }} />
      </div>
      {itemsError && <Alert type="error" showIcon title={itemsError} action={<Button size="small" onClick={() => setItemsRetry((value) => value + 1)}>Retry</Button>} />}
      <Table<PlannedAnalysisTask> rowKey="id" size="small" dataSource={items?.results ?? []} loading={loading}
        scroll={{ x: 790 }} locale={{ emptyText: 'No matching results' }}
        pagination={{ current: page, pageSize: 20, total: items?.count ?? 0, showSizeChanger: false, hideOnSinglePage: true,
          onChange: (value) => { setPage(value); setExpanded([]); } }}
        expandable={canViewAnalysis ? {
          expandedRowKeys: expanded, onExpandedRowsChange: (keys) => setExpanded([...keys].slice(-1)),
          rowExpandable: (item) => Boolean(item.analysis_id) && item.status !== 'running',
          expandedRowRender: (item) => item.analysis_id
            ? <AnalysisResults id={item.analysis_id} canViewWindows={canViewWindows} /> : null,
        } : undefined}
        columns={[
          { title: 'Serial', dataIndex: 'serial_number', render: (value, item) => <Link to={`/serial-batches/${batchId}/serials/${item.device_run}`}>{value}</Link> },
          { title: 'Test', dataIndex: 'test_name' },
          { title: 'Section', render: (_, item) => item.section_name ? <span title={item.config_name}>{item.section_name}</span> : '—' },
          { title: 'Result', render: (_, item) => resultTag(item) },
          { title: 'Anomalous windows', render: (_, item) => item.status === 'succeeded' ? `${item.anomaly_count} / ${item.window_count}` : '—' },
          { title: 'Threshold 1', dataIndex: 'threshold', render: (value) => value == null ? '—' : String(value) },
          { title: 'Threshold 2', dataIndex: 'critical_threshold', render: (value) => value == null ? '—' : String(value) },
        ]} />
    </> }]} />}
  </section>;
}
