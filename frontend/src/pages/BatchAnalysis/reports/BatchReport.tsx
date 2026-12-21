import { Link, useModel } from '@umijs/max';
import { Alert, Button, Input, Select, Space, Table, Tag } from 'antd';
import { useEffect, useState } from 'react';
import useOpenedImages from '@/hooks/useOpenedImages';
import { analysisJobs, type BatchDecisionFilter, type BatchReportSort, type ReportSerial, type ReportSerials } from '@/services/analysisJobs';
import SerialPdfButton from './SerialPdfButton';
import ImageLinks from './ImageLinks';

export default function BatchReport({ id, batchId, revision, visible, jobRunning, canViewReport }: {
  id: string; batchId: string; revision: string; visible: boolean; jobRunning: boolean; canViewReport: boolean;
}) {
  const [data, setData] = useState<ReportSerials>();
  const [search, setSearch] = useState('');
  const [decision, setDecision] = useState<BatchDecisionFilter | 'all'>('all');
  const [test, setTest] = useState<string>();
  const [sort, setSort] = useState<BatchReportSort>('serial');
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string>();
  const [reload, setReload] = useState(0);
  const { initialState } = useModel('@@initialState');
  const { opened, markOpened } = useOpenedImages(initialState?.currentUser?.id, id);
  useEffect(() => {
    if (!visible) return;
    const controller = new AbortController();
    setLoading(true);
    setError(undefined);
    const timer = setTimeout(() => {
      analysisJobs.serials(id, search, decision === 'all' ? undefined : decision, controller.signal, test, sort).then((result) => {
        if (!controller.signal.aborted) setData(result);
      }).catch((failure) => { if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Could not load the dashboard.'); })
        .finally(() => { if (!controller.signal.aborted) setLoading(false); });
    }, search ? 250 : 0);
    return () => { controller.abort(); clearTimeout(timer); };
  }, [id, search, decision, test, sort, revision, reload, visible]);
  const reportPath = (serial: string) => `/serial-batches/${batchId}/analysis/${id}/serials/${serial}`;
  return <section className="batch-report" aria-label="Batch report">
    <div className="batch-report-controls">
      <Input aria-label="Search report serials" placeholder="Search by serial number, section, or test" allowClear value={search}
        onChange={(event) => setSearch(event.target.value)} />
      <Select aria-label="Report status filter" value={decision} options={[
        { value: 'all', label: 'All statuses' }, { value: 'needs_review', label: 'Needs review' },
        { value: 'anomaly', label: 'Anomalies only' }, { value: 'normal', label: 'Normal only' },
        { value: 'unassessed', label: 'Not evaluated' },
      ]} onChange={setDecision} />
      <Select aria-label="Report test filter" value={test ?? 'all'} options={[{ value: 'all', label: 'All tests' },
        ...(data?.tests ?? []).map((item) => ({ value: item.test_id, label: item.test_name }))]}
        onChange={(value) => setTest(value === 'all' ? undefined : value)} />
      <Select aria-label="Report sort" className="batch-report-sort" value={sort} options={[
        { value: 'serial', label: 'Serial number (A–Z)' },
        { value: 'anomalous_sections', label: 'Most anomalous sections' },
        { value: 'severity', label: 'Most anomalous tests' },
      ]} onChange={setSort} />
      {jobRunning && <Button loading={loading} onClick={() => setReload((value) => value + 1)}>Refresh report</Button>}
    </div>
    {error && <Alert type="error" showIcon title={error} action={<Button onClick={() => setReload((value) => value + 1)}>Retry</Button>} />}
    <Table<ReportSerial> rowKey="id" size="small" dataSource={data?.results ?? []} loading={loading}
      scroll={{ x: 850 }} locale={{ emptyText: 'No rows match the current filters.' }}
      pagination={false} columns={[
        { title: 'Serial', dataIndex: 'serial_number', render: (value) => <strong>{value}</strong> },
        { title: 'Status', render: (_, serial) => <Tag color={serial.decision === 'anomaly' ? 'error' : serial.decision === 'normal' ? 'success' : 'default'}>
          {serial.decision === 'anomaly' ? 'Anomaly' : serial.decision === 'normal' ? 'Normal' : 'Not evaluated'}
        </Tag> },
        { title: 'Coverage', render: (_, serial) => `${serial.evaluated_tests}/${serial.test_count} evaluated tests` },
        { title: 'Highlights', render: (_, serial) => <Space size={[4, 4]} wrap>{serial.tests.map((item) =>
          <Tag key={item.id} color={item.anomalous_sections ? 'error' : !item.evaluated ? 'warning' : 'default'}>
            {item.name}: {item.status === 'missing_test' ? 'Missing' : item.status === 'unconfigured' ? 'No model'
              : !item.evaluated ? 'Not evaluated' : `${item.anomalous_sections}/${item.total_sections}`}
          </Tag>)}</Space> },
        { title: 'Reports', render: (_, serial) => canViewReport
          ? <Space size="small" wrap><Link to={reportPath(serial.id)}>Open all charts</Link>
            <SerialPdfButton jobId={id} deviceId={serial.id} serialNumber={serial.serial_number} />
          </Space> : <Tag>No report access</Tag> },
        { title: 'Images', render: (_, serial) => <Space direction="vertical" size={0}>
          {(serial.images?.length ?? 0) > 0 ? canViewReport ? <ImageLinks jobId={id} images={serial.images}
            opened={opened} markOpened={markOpened} />
            : <Tag>No image access</Tag>
            : <span className="batch-report-muted">{serial.images_requested ? 'No images' : 'Not requested'}</span>}
          {serial.image_failures > 0 && <Tag color="warning">Image generation failed ({serial.image_failures})</Tag>}
        </Space> },
      ]} />
  </section>;
}
