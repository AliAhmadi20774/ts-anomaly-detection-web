import { Link } from '@umijs/max';
import { DownloadOutlined } from '@ant-design/icons';
import { Alert, Button, Dropdown, Image, Input, Select, Space, Table, Tag } from 'antd';
import { useEffect, useState } from 'react';
import { batchAnalyses, type ReportSerial, type ReportSerials } from '@/services/batchAnalyses';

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
  const [preview, setPreview] = useState<string>();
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
  return <section className="batch-report" aria-label="Batch report">
    <div className="batch-report-controls">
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
    <Table<ReportSerial> rowKey="id" size="small" dataSource={data?.results ?? []} loading={loading}
      scroll={{ x: 850 }} locale={{ emptyText: 'No rows match the current filters.' }}
      pagination={{ current: page, pageSize: 20, total: data?.count ?? 0, hideOnSinglePage: true,
        showSizeChanger: false, onChange: setPage }} columns={[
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
        { title: 'Reports', render: (_, serial) => canViewReport ? <Space size={[12, 4]} wrap>
          <Link to={reportPath(serial.id)}>Open report</Link>
          {serial.tests.map((item) => <Link key={item.id} to={reportPath(serial.id, item.id)}>{item.name}</Link>)}
        </Space> : <Tag>No report access</Tag> },
        { title: 'Images', render: (_, serial) => <Space direction="vertical" size={0}>
          {(serial.images?.length ?? 0) > 0 ? canViewReport ? <Dropdown trigger={['click']} menu={{
            items: serial.images.map((image) => ({ key: image.analysis_id,
              label: `${image.test_name} · ${image.section_name} · ${image.config_name}` })),
            onClick: ({ key }) => setPreview(key),
          }}><Button type="link" size="small">Images ({serial.images.length})</Button></Dropdown>
            : <Tag>No image access</Tag>
            : <span className="batch-report-muted">{serial.images_requested ? 'No images' : 'Not requested'}</span>}
          {serial.image_failures > 0 && <Tag color="warning">Image generation failed ({serial.image_failures})</Tag>}
        </Space> },
      ]} />
    {preview && <Image alt="Analysis image" style={{ display: 'none' }} preview={{ open: true, src: batchAnalyses.imageUrl(id, preview),
      onOpenChange: (open) => { if (!open) setPreview(undefined); },
      actionsRender: (actions) => <Space>{actions}<Button aria-label="Download PNG" type="text" shape="circle"
        icon={<DownloadOutlined />} href={batchAnalyses.imageUrl(id, preview, true)} style={{ color: '#fff' }} /></Space>,
    }} />}
  </section>;
}
