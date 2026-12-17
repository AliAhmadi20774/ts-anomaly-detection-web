import { ArrowLeftOutlined, ArrowRightOutlined, CheckCircleFilled, CheckOutlined, CloudUploadOutlined, FileSearchOutlined, FileTextOutlined, ImportOutlined } from '@ant-design/icons';
import { PageContainer } from '@ant-design/pro-components';
import { useAccess, useNavigate } from '@umijs/max';
import {
  Alert, Button, Card, Collapse, Descriptions, Input, List, Modal, Select, Space,
  Table, Tag, theme, Typography, Upload,
} from 'antd';
import type { TableColumnsType, UploadFile } from 'antd';
import type { CSSProperties } from 'react';
import { useEffect, useRef, useState } from 'react';
import { deviceOptions, type SelectOption } from '@/services/definitions';
import { type DatDevice, type DatFilePreview, type DatImportResult, type DatPreview, type DatTest, importDatFiles, previewDatFiles } from '@/services/datPreview';
import { formatTehranDateTime } from '@/utils/dateTime';
import './index.css';

const importSteps = ['Select files', 'Review preview', 'Import batch'];

function fileSize(bytes: number) {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 ** 2) return `${(bytes / 1024).toFixed(1)} KiB`;
  return `${(bytes / 1024 ** 2).toFixed(1)} MiB`;
}

function TestDetails({ test }: { test: DatTest }) {
  const table = test.flat_result_table;
  return (
    <Space orientation="vertical" style={{ width: '100%' }}>
      <Descriptions size="small" column={{ xs: 1, sm: 2 }} items={[
        { key: 'operator', label: 'Operator from DAT', children: test.operator_name || 'Not provided' },
        { key: 'date', label: 'Date from DAT', children: test.date_raw || 'Not provided' },
        { key: 'rate', label: 'Sample rate from definition', children: test.sample_rate_hz == null ? 'Not matched' : `${test.sample_rate_hz} Hz` },
      ]} />
      <Table rowKey={(_, index) => String(index)} size="small" pagination={false} dataSource={test.signals} scroll={{ x: 650 }} columns={[
        { title: 'Signal', dataIndex: 'name' },
        { title: 'Samples', dataIndex: 'sample_count' },
        { title: 'Invalid values', dataIndex: 'non_finite_count' },
        { title: 'First 5 values', dataIndex: 'sample', render: (values: (number | null)[]) => values.map((value) => value == null ? 'Invalid' : String(value)).join(', ') },
      ]} />
      {table && <Card size="small" title={`Flat results · ${table.row_count} rows`}>
        {!table.valid_shape && <Alert type="warning" title="Inconsistent table rows or columns" />}
        <Table size="small" pagination={false} rowKey={(_, index) => String(index)} scroll={{ x: 'max-content' }}
          dataSource={table.sample_rows} locale={{ emptyText: 'No rows' }}
          columns={table.columns.map((name, index) => ({ title: name, key: String(index), render: (_, row: string[]) => row[index] }))}
        />
        <Typography.Text type="secondary">Showing up to 5 rows.</Typography.Text>
      </Card>}
    </Space>
  );
}

function DeviceDetails({ device }: { device: DatDevice }) {
  return (
    <Card size="small" title={`${device.device_series} / ${device.serial_number}`}>
      {device.tests.length ? <Collapse items={device.tests.map((test, index) => ({
        key: String(index), label: `${test.name} · ${test.signals.length} signals`, children: <TestDetails test={test} />,
      }))} /> : <Typography.Text type="secondary">No tests in this device entry.</Typography.Text>}
    </Card>
  );
}

export default function DatPreviewPage() {
  const { token } = theme.useToken();
  const access = useAccess();
  const navigate = useNavigate();
  const [files, setFiles] = useState<UploadFile[]>([]);
  const [managingFiles, setManagingFiles] = useState(false);
  const [fileSearch, setFileSearch] = useState('');
  const [deviceType, setDeviceType] = useState<string>();
  const [deviceChoices, setDeviceChoices] = useState<SelectOption[]>([]);
  const [loadingDevices, setLoadingDevices] = useState(false);
  const [preview, setPreview] = useState<DatPreview>();
  const [importResult, setImportResult] = useState<DatImportResult>();
  const [error, setError] = useState<string>();
  const [operation, setOperation] = useState<'preview' | 'import' | null>(null);
  const busy = operation !== null;
  const importing = operation === 'import';
  const requestRef = useRef<AbortController | undefined>(undefined);
  const stepHeading = useRef<HTMLHeadingElement>(null);
  const previousStep = useRef(0);
  useEffect(() => () => requestRef.current?.abort(), []);
  useEffect(() => {
    let active = true;
    setLoadingDevices(true);
    deviceOptions().then((choices) => { if (active) setDeviceChoices(choices); })
      .catch((failure) => { if (active) setError(failure instanceof Error ? failure.message : 'Unable to load device types.'); })
      .finally(() => { if (active) setLoadingDevices(false); });
    return () => { active = false; };
  }, []);

  const searchDevices = async (search: string) => {
    setLoadingDevices(true);
    try {
      const selected = deviceChoices.find((choice) => choice.value === deviceType);
      setDeviceChoices(await deviceOptions(search, selected));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : 'Unable to load device types.');
    } finally {
      setLoadingDevices(false);
    }
  };

  const replaceFiles = (selected: UploadFile[]) => {
    if (!deviceType || busy || !selected.length) return;
    setFiles(selected);
    setPreview(undefined);
    setImportResult(undefined);
    setError(undefined);
  };

  const removeFile = (uid: string) => {
    setFiles((previous) => previous.filter((file) => file.uid !== uid));
    setPreview(undefined);
    setImportResult(undefined);
    setError(undefined);
  };

  const clearSelection = () => {
    setFiles([]);
    setPreview(undefined);
    setImportResult(undefined);
    setError(undefined);
  };

  const selectedBytes = files.reduce((total, file) => total + (file.size ?? 0), 0);
  const selectionLabel = `${files.length} ${files.length === 1 ? 'file' : 'files'} selected`;
  const visibleFiles = files.filter((file) => file.name.toLowerCase().includes(fileSearch.trim().toLowerCase()));
  const fileError = files.length > 100 ? 'Select no more than 100 files.'
    : files.some((file) => !file.name.toLowerCase().endsWith('.dat')) ? 'Select DAT files only.'
    : files.some((file) => (file.size ?? 0) > 32 * 1024 * 1024) ? 'Each file must be 32 MiB or smaller.'
    : selectedBytes > 128 * 1024 * 1024 ? 'The selection must be 128 MiB or smaller.'
    : undefined;

  const handlePreview = async () => {
    const controller = new AbortController();
    requestRef.current = controller;
    setOperation('preview');
    setError(undefined);
    setPreview(undefined);
    setImportResult(undefined);
    try {
      const selected = files.flatMap((file) => file.originFileObj ? [file.originFileObj] : []);
      const result = await previewDatFiles(selected, deviceType!, controller.signal);
      if (!controller.signal.aborted) setPreview(result);
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Preview failed.');
    } finally {
      if (requestRef.current === controller) {
        requestRef.current = undefined;
        setOperation(null);
      }
    }
  };

  const readyCurrentFiles = preview?.files.flatMap((item) => {
    const file = files[item.index]?.originFileObj;
    return item.status === 'ready' && item.format === 'current' && file ? [file] : [];
  }) ?? [];

  const handleImport = async () => {
    const controller = new AbortController();
    requestRef.current = controller;
    setOperation('import');
    setError(undefined);
    try {
      const result = await importDatFiles(readyCurrentFiles, deviceType!, controller.signal);
      if (!controller.signal.aborted) {
        setImportResult(result);
        if (result.summary.imported > 0) {
          setFiles([]);
          setPreview(undefined);
        }
      }
    } catch (failure) {
      if (!controller.signal.aborted) setError(failure instanceof Error ? failure.message : 'Import failed.');
    } finally {
      if (requestRef.current === controller) {
        requestRef.current = undefined;
        setOperation(null);
      }
    }
  };

  const batch = importResult?.batch;
  const imported = Boolean(importResult?.summary.imported);
  const currentStep = imported ? 2 : preview ? 1 : 0;
  const excludedFiles = preview ? preview.files.length - readyCurrentFiles.length : 0;
  const importIssues = importResult?.files.filter((file) => file.status !== 'imported') ?? [];
  const deviceName = deviceChoices.find((option) => option.value === deviceType)?.label;
  useEffect(() => {
    if (previousStep.current !== currentStep) stepHeading.current?.focus();
    previousStep.current = currentStep;
  }, [currentStep]);

  const editSelection = () => {
    setPreview(undefined);
    setImportResult(undefined);
    setError(undefined);
  };

  const columns: TableColumnsType<DatFilePreview> = [
    { title: 'File', dataIndex: 'name', ellipsis: true },
    { title: 'Size', dataIndex: 'size', width: 100, render: fileSize },
    { title: 'Status', width: 150, render: (_, record) => {
      if (record.status === 'error') return <Tag color="error">Unreadable</Tag>;
      if (record.format === 'legacy') return <Tag color="default">Preview only</Tag>;
      return record.status === 'ready' ? <Tag color="success">Ready</Tag> : <Tag color="warning">Needs attention</Tag>;
    } },
    { title: 'Details', render: (_, record) => record.error || record.warnings?.[0] || `${record.devices?.length || 0} device entries` },
  ];

  return (
    <PageContainer title="Import DAT files" subTitle="Create a measurement batch for one device type.">
      <div className="dat-workflow" style={{
        '--dat-accent': token.colorPrimaryText,
        '--dat-accent-bg': token.colorPrimaryBg,
        '--dat-accent-border': token.colorPrimaryBorder,
        '--dat-border': token.colorBorderSecondary,
        '--dat-muted': token.colorTextSecondary,
        '--dat-surface': token.colorFillAlter,
        '--dat-success': token.colorSuccessText,
        '--dat-success-bg': token.colorSuccessBg,
      } as CSSProperties}>
        <ol className="dat-progress" aria-label="Import steps">
          {importSteps.map((label, index) => (
            <li key={label} aria-current={index === currentStep ? 'step' : undefined}>
              <span className="dat-step-number" aria-hidden="true">{index < currentStep || imported ? <CheckOutlined /> : index + 1}</span>
              <span>{label}</span>
            </li>
          ))}
        </ol>
        {error && <Alert type="error" showIcon title={error} />}

        {currentStep === 0 && <Card className="dat-panel" title={<h2 ref={stepHeading} tabIndex={-1}>Build your batch</h2>}>
          <div className="dat-device-field">
            <label htmlFor="dat-device-type">Device type</label>
            <Select id="dat-device-type" aria-label="Device type" placeholder="Select device type" value={deviceType}
              showSearch filterOption={false} options={deviceChoices} loading={loadingDevices}
              onSearch={searchDevices} onFocus={() => searchDevices('')} disabled={busy}
              onChange={(value: string) => { setDeviceType(value); clearSelection(); }} size="large"
            />
          </div>
          <Upload.Dragger multiple accept=".dat" disabled={busy || !deviceType} fileList={files} showUploadList={false}
            classNames={{ root: 'dat-picker', trigger: files.length ? 'dat-dropzone dat-dropzone-selected' : 'dat-dropzone' }}
            beforeUpload={(file, selection) => {
              if (file === selection[0]) replaceFiles(selection.map((item, index) => ({
                uid: String(index), name: item.name, size: item.size, type: item.type, originFileObj: item,
              })));
              return Upload.LIST_IGNORE;
            }}
          >
            <span className="dat-pick-icon" aria-hidden="true">{files.length ? <FileTextOutlined /> : <CloudUploadOutlined />}</span>
            <span className="dat-pick-title" role="status">
              {files.length ? selectionLabel : 'Drop DAT files here'}
            </span>
            <span className="dat-pick-hint">
              {files.length ? `${fileSize(selectedBytes)} total · Browse to replace files`
                : deviceType ? 'Or click to browse. Choose all files for this batch together.' : 'Choose a device type first.'}
            </span>
          </Upload.Dragger>
          <div className="dat-selection-tools">
            <Typography.Text type="secondary">Up to 100 files · 32 MiB per file · 128 MiB total</Typography.Text>
            {!!files.length && <Space wrap>
              <Button onClick={() => { setFileSearch(''); setManagingFiles(true); }} disabled={busy}>Manage files</Button>
              <Button type="text" disabled={busy} onClick={clearSelection}>Clear selection</Button>
            </Space>}
          </div>
          {fileError && <Alert type="warning" showIcon title={fileError} />}
          <div className="dat-card-footer">
            <Typography.Text type="secondary">Preview checks the files without saving a batch.</Typography.Text>
            <Space wrap>
              {busy && <Button onClick={() => requestRef.current?.abort()}>Cancel preview</Button>}
              <Button type="primary" size="large" icon={<FileSearchOutlined />} loading={busy}
                disabled={!deviceType || !files.length || Boolean(fileError) || busy} onClick={handlePreview}>Preview files</Button>
            </Space>
          </div>
        </Card>}

        <Modal open={managingFiles} title="Manage selected files" onCancel={() => setManagingFiles(false)}
          footer={<Button type="primary" onClick={() => setManagingFiles(false)}>Done</Button>}>
          <Space orientation="vertical" style={{ width: '100%' }}>
            <Typography.Text type="secondary">{selectionLabel} · {fileSize(selectedBytes)}</Typography.Text>
            <Input aria-label="Search file names" placeholder="Search file names" allowClear value={fileSearch} onChange={(event) => setFileSearch(event.target.value)} />
            <List className="dat-managed-files" size="small" dataSource={visibleFiles}
              locale={{ emptyText: files.length ? 'No matching file names' : 'No files selected' }}
              renderItem={(item) => <List.Item actions={[
                <Button key="remove" type="text" aria-label={`Remove ${item.name}`} onClick={() => removeFile(item.uid)}>Remove</Button>,
              ]}>
                <Typography.Text ellipsis={{ tooltip: item.name }}>{item.name}</Typography.Text>
              </List.Item>}
            />
          </Space>
        </Modal>

        {!!importIssues.length && <Alert type={imported ? 'warning' : 'error'} showIcon
          title={imported ? 'Some files could not be imported' : 'No files were imported'}
          description={<List className="dat-managed-files" size="small" dataSource={importIssues} renderItem={(item) => (
            <List.Item><span><strong>{item.name}</strong> — {item.errors?.join('; ') || item.status}</span></List.Item>
          )} />}
        />}
        {imported && importResult && <Card className="dat-panel">
          <div className="dat-receipt">
            <CheckCircleFilled aria-hidden="true" />
            <h2 ref={stepHeading} tabIndex={-1}>Batch imported</h2>
            <p>{importResult.summary.imported} {importResult.summary.imported === 1 ? 'file' : 'files'} and {importResult.summary.test_runs} {importResult.summary.test_runs === 1 ? 'test run' : 'test runs'} saved.</p>
            {batch && <Typography.Text type="secondary">{batch.devices.length} serials · {formatTehranDateTime(batch.created_at)}</Typography.Text>}
            <Space wrap size="middle">
              <Button onClick={clearSelection}>Import another batch</Button>
              {batch && access.canViewSerialBatches && <Button type="primary" icon={<ArrowRightOutlined />}
                onClick={() => navigate(`/serial-batches/${batch.id}`)}>Open serial batch</Button>}
            </Space>
          </div>
        </Card>}

        {preview && <Card className="dat-panel" title={<h2 ref={stepHeading} tabIndex={-1}>Selection summary</h2>}>
          <div className="dat-review-header">
            <div>
              <Typography.Text strong>{deviceName}</Typography.Text>
              <p>{excludedFiles ? `${excludedFiles} ${excludedFiles === 1 ? 'file will' : 'files will'} be left out of the batch. Check the file list for details.`
                : 'All selected files are ready to import.'}</p>
            </div>
            <Space wrap>
              <Button icon={<ArrowLeftOutlined />} disabled={busy} onClick={editSelection}>Change selection</Button>
              {!!readyCurrentFiles.length && <Button type="primary" size="large" icon={<ImportOutlined />} loading={importing} disabled={busy} onClick={handleImport}>
                Import {readyCurrentFiles.length} ready {readyCurrentFiles.length === 1 ? 'file' : 'files'}
              </Button>}
            </Space>
          </div>
          <dl className="dat-review-stats">
            {[
              ['Ready to import', readyCurrentFiles.length], ['Excluded', excludedFiles],
              ['Devices found', preview.summary.devices], ['Tests found', preview.summary.tests], ['Signals found', preview.summary.signals],
            ].map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
          </dl>
          <Table<DatFilePreview> columns={columns} dataSource={preview.files} rowKey="index" size="small" pagination={{ defaultPageSize: 10 }} scroll={{ x: 680 }}
            expandable={{ rowExpandable: (record) => Boolean(record.devices?.length), expandedRowRender: (record) => (
              <Space orientation="vertical" style={{ width: '100%' }}>
                {!!record.warnings?.length && <Alert type="warning" showIcon title="Review before importing" description={
                  <List size="small" dataSource={record.warnings} renderItem={(warning) => <List.Item>{warning}</List.Item>} />
                } />}
                {record.devices?.map((device, index) => <DeviceDetails key={index} device={device} />)}
              </Space>
            ) }}
          />
        </Card>}
      </div>
    </PageContainer>
  );
}
