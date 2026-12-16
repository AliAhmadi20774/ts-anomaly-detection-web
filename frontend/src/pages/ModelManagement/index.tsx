import { PlusOutlined } from '@ant-design/icons';
import type { ActionType, ProColumns } from '@ant-design/pro-components';
import { ModalForm, PageContainer, ProTable } from '@ant-design/pro-components';
import { useModel } from '@umijs/max';
import { Alert, App, Button, Descriptions, Drawer, Form, Input, InputNumber, Space, Spin, Tag, Typography } from 'antd';
import { useEffect, useRef, useState } from 'react';
import { listPagination, listTableDefaults } from '@/components/ListFilters';
import { hasPermission } from '@/services/auth';
import { type ManagedModelDetail, type ManagedModelVersion, type ModelCatalogFilters, type PreprocessingStep, managedModels } from '@/services/modelManagement';
import { CatalogFilters, formatSectionPath, SectionScopeFields, type SectionScope, statusLabels } from './CatalogFilters';
import { buildPreprocessing, PreprocessingFields, type StepDraft } from './PreprocessingFields';

type VersionForm = {
  display_name?: string;
  version: number;
  hidden_size: number;
  num_layers: number;
  dropout: number;
  sample_rate_hz: number;
  features: string;
  steps: StepDraft[];
};

const required = [{ required: true }];
const fullWidth = { width: '100%' };
const initialVersion: Partial<VersionForm> = { dropout: 0, steps: [{ kind: 'window', tail: 'drop' }] };

function describeStep(step: PreprocessingStep): string {
  if (step.type === 'window') return `Windowing: ${step.size} processed samples; ${step.tail} incomplete tails`;
  if (step.type === 'resample') return `Resampling: ${step.method}`;
  if (step.method === 'standardize') return `Standardization: mean [${step.mean.join(', ')}]; scale [${step.scale.join(', ')}]`;
  if (step.method === 'minmax') return `Min-max scaling: scale [${step.scale.join(', ')}]; offset [${step.offset.join(', ')}]; range [${step.range.join(', ')}]; clipping ${step.clip ? 'on' : 'off'}`;
  return 'Normalization: none';
}

function stepDescriptions(steps: PreprocessingStep[]) {
  const occurrences = new Map<string, number>();
  return steps.map((step) => {
    const description = describeStep(step);
    const occurrence = (occurrences.get(description) ?? 0) + 1;
    occurrences.set(description, occurrence);
    return { key: `${description}:${occurrence}`, description };
  });
}

export default function ModelManagementPage() {
  const { initialState } = useModel('@@initialState');
  const user = initialState?.currentUser;
  const canManage = hasPermission(user, 'algorithms.manage_models');
  const canViewHierarchy = ['devices.view_devicetype', 'devices.view_testdefinition', 'algorithms.view_testsection']
    .every((permission) => hasPermission(user, permission));
  const canViewUsage = canViewHierarchy && hasPermission(user, 'algorithms.view_sectionmodelconfig');
  const { message } = App.useApp();
  const table = useRef<ActionType | undefined>(undefined);
  const [creating, setCreating] = useState(false);
  const [detailId, setDetailId] = useState<string>();
  const [details, setDetails] = useState<ManagedModelDetail>();
  const [detailError, setDetailError] = useState<string>();
  const [metadataOpen, setMetadataOpen] = useState(false);
  const [trainingScope, setTrainingScope] = useState<SectionScope>({});
  const [filters, setFilters] = useState<ModelCatalogFilters>({});
  const [uploading, setUploading] = useState<ManagedModelVersion>();
  const [file, setFile] = useState<File>();
  const [loadError, setLoadError] = useState<string>();
  const [formError, setFormError] = useState<string>();

  useEffect(() => {
    setDetails(undefined);
    setDetailError(undefined);
    if (!detailId) return;
    const controller = new AbortController();
    managedModels.detail(detailId, controller.signal).then(setDetails).catch((error) => {
      if (!controller.signal.aborted) setDetailError(error.message);
    });
    return () => controller.abort();
  }, [detailId]);

  const openCreate = () => {
    setTrainingScope({});
    setFormError(undefined);
    setCreating(true);
  };

  const openMetadata = (record: ManagedModelDetail) => {
    const target = record.trained_for;
    setTrainingScope(target ? { device_type: target.device_type_id, test: target.test_id, section: target.id } : {});
    setFormError(undefined);
    setMetadataOpen(true);
  };

  const trainingPicker = (initial?: ManagedModelDetail['trained_for']) => canViewHierarchy && <Form.Item
    label="Trained for" extra="Optional. Select the section used for training. You can use this model in other sections.">
    <SectionScopeFields value={trainingScope} onChange={setTrainingScope} initial={initial} />
  </Form.Item>;

  const checkTrainingScope = () => {
    if (canViewHierarchy && trainingScope.device_type && !trainingScope.section) {
      throw new Error('Select a training section or clear the device type.');
    }
  };

  const create = async (values: VersionForm) => {
    setFormError(undefined);
    try {
      checkTrainingScope();
      const features = values.features.split(/\r?\n/).map((feature) => feature.trim()).filter(Boolean);
      if (!features.length || new Set(features).size !== features.length) throw new Error('Enter at least one input name. Input names must be unique.');
      const steps = buildPreprocessing(values.steps ?? [], features.length);
      await managedModels.create({
        version: values.version,
        display_name: values.display_name?.trim(),
        trained_for_id: trainingScope.section,
        architecture_params: { hidden_size: values.hidden_size, num_layers: values.num_layers, dropout: values.dropout },
        input_spec: {
          sample_rate_hz: values.sample_rate_hz,
          features,
        },
        preprocessing: { schema_version: 1, steps },
      });
      message.success('Model version created. Upload its weights to make it ready.');
      void table.current?.reload();
      return true;
    } catch (error) {
      setFormError(error instanceof Error ? error.message : 'Could not create the model version.');
      return false;
    }
  };

  const saveMetadata = async (values: { display_name?: string }) => {
    if (!details) return false;
    setFormError(undefined);
    try {
      checkTrainingScope();
      const updated = await managedModels.updateMetadata(details.id, {
        display_name: values.display_name?.trim() ?? '',
        trained_for_id: canViewHierarchy ? trainingScope.section ?? null : undefined,
      });
      setDetails(updated);
      void table.current?.reload();
      return true;
    } catch (error) {
      setFormError(error instanceof Error ? error.message : 'Could not update model details.');
      return false;
    }
  };

  const upload = async () => {
    if (!uploading) return false;
    if (uploading.status === 'awaiting_weights' && !file) {
      setFormError('Choose a weights file.');
      return false;
    }
    setFormError(undefined);
    try {
      if (uploading.status === 'needs_validation') await managedModels.validateWeights(uploading.id);
      else if (file) await managedModels.upload(uploading.id, file);
      message.success('Weights validated. This version is ready for Sections.');
      void table.current?.reload();
      return true;
    } catch (error) {
      setFormError(error instanceof Error ? error.message : 'Could not register weights.');
      return false;
    }
  };

  const columns: ProColumns<ManagedModelVersion>[] = [
    { title: 'Model', key: 'model', render: (_, record) => <Space orientation="vertical" size={0}>
      <Typography.Text strong>{record.display_name || record.algorithm_name}</Typography.Text>
      {record.display_name && <Typography.Text type="secondary">{record.algorithm_name}</Typography.Text>}
    </Space> },
    { title: 'Version', dataIndex: 'version', width: 90 },
    { title: 'Inputs in order', renderText: (_, record) => record.input_spec.features.join(', ') },
    { title: 'Model input rate (Hz)', renderText: (_, record) => record.input_spec.sample_rate_hz ?? '—', width: 170 },
    ...(canViewUsage ? [{
      title: 'Used in', key: 'used_in', width: 140,
      render: (_: unknown, record: ManagedModelVersion) => record.used_in_count
        ? <Button type="link" onClick={() => setDetailId(record.id)}>
          {record.used_in_count} {record.used_in_count === 1 ? 'section' : 'sections'}
        </Button>
        : <Typography.Text type="secondary">Not assigned</Typography.Text>,
    }] : []),
    { title: 'Status', width: 175, render: (_, record) => {
      const { label, color } = statusLabels[record.status];
      return <Tag color={color}>{label}</Tag>;
    } },
    {
      title: 'Actions', valueType: 'option', width: 210,
      render: (_, record) => [<Button key="details" type="link" onClick={() => setDetailId(record.id)}>View details</Button>,
        canManage && (record.status === 'awaiting_weights' || record.status === 'needs_validation') &&
        <Button key="weights" type="link" onClick={() => {
          setFormError(undefined); setFile(undefined); setUploading(record);
        }}>{record.status === 'awaiting_weights' ? 'Upload weights' : 'Validate weights'}</Button>],
    },
  ];

  return <PageContainer title="Models" subTitle="Register trained LSTM autoencoder versions for use in Sections.">
    {loadError && <Alert type="error" showIcon title={loadError} style={{ marginBottom: 16 }} />}
    <ProTable<ManagedModelVersion> actionRef={table} columns={columns} rowKey="id"
      {...listTableDefaults}
      headerTitle={<CatalogFilters value={filters} onChange={setFilters} canViewUsage={canViewUsage} />}
      params={{ filters: { ...filters, search: filters.search?.trim() || undefined } }} scroll={{ x: 920 }}
      pagination={listPagination}
      request={async ({ current, pageSize, filters: appliedFilters }) => {
        setLoadError(undefined);
        const page = await managedModels.list(current, pageSize, appliedFilters);
        return { data: page.results, success: true, total: page.count };
      }}
      onRequestError={(error) => setLoadError(error.message)}
      toolBarRender={() => canManage ? [<Button key="new" type="primary" icon={<PlusOutlined />} onClick={openCreate}>New model version</Button>] : []}
    />

    {detailId && <Drawer open title={details ? `${details.display_name || details.algorithm_name} v${details.version}` : 'Model details'}
      onClose={() => setDetailId(undefined)}
      extra={details && canManage && <Button onClick={() => openMetadata(details)}>Edit details</Button>}>
      {detailError && <Alert type="error" showIcon title={detailError} />}
      {!details && !detailError && <Spin />}
      {details && <>
      <Descriptions column={1} size="small" bordered>
        <Descriptions.Item label="Algorithm">{details.algorithm_name}</Descriptions.Item>
        <Descriptions.Item label="Status"><Tag color={statusLabels[details.status].color}>{statusLabels[details.status].label}</Tag></Descriptions.Item>
        <Descriptions.Item label="Model input rate">{details.input_spec.sample_rate_hz == null ? 'Not recorded' : `${details.input_spec.sample_rate_hz} Hz`}</Descriptions.Item>
        {canViewHierarchy && <Descriptions.Item label="Trained for">
          {details.trained_for ? formatSectionPath(details.trained_for) : 'Not recorded'}
        </Descriptions.Item>}
        {Object.entries(details.architecture_params ?? {}).map(([name, value]) =>
          <Descriptions.Item key={name} label={name.replaceAll('_', ' ')}>{JSON.stringify(value)}</Descriptions.Item>)}
      </Descriptions>
      {canViewUsage && <>
        <Typography.Title level={5}>Used in</Typography.Title>
        {details.used_in?.length ? <ul>{details.used_in.map((section) => (
          <li key={section.id}>{formatSectionPath(section)}</li>
        ))}</ul> : <Typography.Text type="secondary">Not assigned to a section.</Typography.Text>}
      </>}
      <Typography.Title level={5}>Inputs in training order</Typography.Title>
      <ol>{details.input_spec.features.map((feature) => <li key={feature}>{feature}</li>)}</ol>
      <Typography.Title level={5}>Preprocessing</Typography.Title>
      {details.preprocessing?.steps.length ? <ol>{stepDescriptions(details.preprocessing.steps).map(({ key, description }) =>
        <li key={key}>{description}</li>)}</ol> : <Typography.Text type="secondary">No preprocessing recorded.</Typography.Text>}
      </>}
    </Drawer>}

    {metadataOpen && details && <ModalForm title="Edit model details" open={metadataOpen} onOpenChange={setMetadataOpen} width={660}
      initialValues={{ display_name: details.display_name }} modalProps={{ destroyOnHidden: true }} onFinish={saveMetadata}>
      {formError && <Alert type="error" showIcon title={formError} style={{ marginBottom: 16 }} />}
      <Form.Item name="display_name" label="Display name"><Input maxLength={160} placeholder="Pump Startup · 500 Hz" /></Form.Item>
      {trainingPicker(details.trained_for)}
    </ModalForm>}

    {creating && <ModalForm<VersionForm> title="New LSTM-AE version" open={creating} onOpenChange={setCreating} width={660}
      modalProps={{ destroyOnHidden: true }} initialValues={initialVersion} onFinish={create}
      submitter={{ searchConfig: { submitText: 'Create version' } }}>
      {formError && <Alert type="error" showIcon title={formError} style={{ marginBottom: 16 }} />}
      <Form.Item name="display_name" label="Display name"><Input maxLength={160} placeholder="Pump Startup · 500 Hz" /></Form.Item>
      {trainingPicker()}
      <Form.Item name="version" label="Version number" rules={required}>
        <InputNumber min={1} precision={0} style={fullWidth} />
      </Form.Item>
      <Space wrap align="start">
        <Form.Item name="hidden_size" label="Hidden size" rules={required}><InputNumber min={1} precision={0} /></Form.Item>
        <Form.Item name="num_layers" label="LSTM layers" rules={required}><InputNumber min={1} precision={0} /></Form.Item>
        <Form.Item name="dropout" label="Dropout" rules={required}><InputNumber min={0} max={1} step={0.05} /></Form.Item>
      </Space>
      <Form.Item name="features" label="Input names in training order" rules={required} extra="Enter one name per line.">
        <Input.TextArea rows={3} placeholder={'current\npressure'} />
      </Form.Item>
      <Form.Item name="sample_rate_hz" label="Model input rate (Hz)" extra="Enter the input rate the model was trained on, after any resampling."
        rules={[{ required: true, type: 'number', min: Number.MIN_VALUE }]}>
        <InputNumber min={0} style={fullWidth} />
      </Form.Item>
      <PreprocessingFields />
    </ModalForm>}

    {uploading && <ModalForm title={`Weights for ${uploading.algorithm_name} v${uploading.version}`}
      open onOpenChange={(open) => { if (!open) setUploading(undefined); }} onFinish={upload}
      modalProps={{ destroyOnHidden: true }} submitter={{ searchConfig: { submitText: 'Validate weights' } }}>
      {formError && <Alert type="error" showIcon title={formError} style={{ marginBottom: 16 }} />}
      {uploading.status === 'awaiting_weights' ?
        <Form.Item label="Weights file" required extra="Choose a PyTorch tensor checkpoint (up to 100 MiB).">
          <Input type="file" onChange={(event) => setFile(event.target.files?.[0])} />
        </Form.Item>
        : <p>The system will check the weights file already registered for this version.</p>}
    </ModalForm>}
  </PageContainer>;
}
