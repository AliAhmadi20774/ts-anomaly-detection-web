import { Link } from '@umijs/max';
import { Alert, Button, Input, Pagination, Select, Spin } from 'antd';
import { useEffect, useState } from 'react';
import { batchAnalyses, type ReportSerials } from '@/services/batchAnalyses';

// Keep the coverage, highlights and filters of legacy's batch dashboard.
export default function BatchReport({ id, batchId, revision, canViewReport }: {
  id: string; batchId: string; revision: string; canViewReport: boolean;
}) {
  const [data, setData] = useState<ReportSerials>();
  const [page, setPage] = useState(1);
  const [search, setSearch] = useState('');
  const [decision, setDecision] = useState<string>();
  const [test, setTest] = useState<string>();
  const [sort, setSort] = useState('serial');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setLoading(true);
    setError(undefined);
    const timer = setTimeout(() => {
      batchAnalyses.serials(id, page, search, decision, controller.signal, test, sort).then((result) => {
        if (!controller.signal.aborted) setData(result);
      }).catch((failure) => { if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Could not load the dashboard.'); })
        .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    }, search ? 250 : 0);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [id, page, search, decision, test, sort, revision, retry]);
  const reportPath = (serial: string, testId?: string) => `/serial-batches/${batchId}/analysis/${id}/serials/${serial}${testId ? `?test=${testId}` : ''}`;
  return <section className="legacy-dashboard" aria-label="Batch report">
    <div className="legacy-dashboard-controls">
      <Input aria-label="Search report serials" placeholder="Search by serial number, section, or test" allowClear value={search}
        onChange={(event) => { setSearch(event.target.value); setPage(1); }} />
      <Select aria-label="Report status filter" value={decision ?? 'all'} options={[
        { value: 'all', label: 'All statuses' }, { value: 'anomaly', label: 'Only anomaly' },
        { value: 'normal', label: 'Only normal' }, { value: 'unassessed', label: 'Not evaluated' },
      ]} onChange={(value) => { setDecision(value === 'all' ? undefined : value); setPage(1); }} />
      <Select aria-label="Report test filter" value={test ?? 'all'} options={[{ value: 'all', label: 'All tests' },
        ...(data?.tests ?? []).map((item) => ({ value: item.test_id, label: item.test_name }))]}
        onChange={(value) => { setTest(value === 'all' ? undefined : value); setPage(1); }} />
      <Select aria-label="Report sort" value={sort} options={[{ value: 'serial', label: 'Sort by serial' }, { value: 'severity', label: 'Sort by severity' }]}
        onChange={(value) => { setSort(value); setPage(1); }} />
    </div>
    {error && <Alert type="error" showIcon title={error} action={<Button onClick={() => setRetry((value) => value + 1)}>Retry</Button>} />}
    <Spin spinning={loading}><div className="legacy-dashboard-table">
      <table><thead><tr><th>Serial</th><th>Status</th><th>Coverage</th><th>Highlights</th><th>Reports</th><th>Images</th></tr></thead>
        <tbody>{data?.results.map((serial) => <tr key={serial.id}>
          <td><strong>{serial.serial_number}</strong></td>
          <td><span className={`legacy-status ${serial.decision}`}>
            {serial.decision === 'anomaly' ? 'Anomaly' : serial.decision === 'normal' ? 'Normal' : 'Not evaluated'}
          </span></td>
          <td>{serial.evaluated_tests}/{serial.test_count} evaluated tests</td>
          <td><div className="legacy-badges">{serial.tests.map((item) => <span key={item.id}
            className={`legacy-badge ${!item.evaluated || item.anomalous_sections ? 'warn' : ''}`}>
            {item.name}: {item.status === 'missing_test' ? 'Missing' : item.status === 'unconfigured' ? 'No model' : !item.evaluated ? 'Not evaluated' : `${item.anomalous_sections}/${item.total_sections}`}
          </span>)}</div></td>
          <td><div className="legacy-report-links">{canViewReport ? <>
            <Link to={reportPath(serial.id)}>Open report</Link>
            {serial.tests.map((item) => <Link key={item.id} className={item.anomalous_sections ? 'danger' : 'secondary'}
              to={reportPath(serial.id, item.id)}>{item.name}</Link>)}
          </> : <span className="legacy-badge">No report access</span>}</div></td>
          <td><span className="legacy-badge">No images</span></td>
        </tr>)}</tbody></table>
      {!loading && data?.count === 0 && <div className="legacy-empty">No rows match the current filters.</div>}
    </div></Spin>
    <Pagination current={page} pageSize={20} total={data?.count ?? 0} hideOnSinglePage showSizeChanger={false} onChange={setPage} />
  </section>;
}
