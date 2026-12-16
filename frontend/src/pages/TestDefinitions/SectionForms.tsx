import { Alert, Col, Form, Input, InputNumber, Modal, Row, Select, Typography } from 'antd';
import { useMemo, useState } from 'react';
import type { SignalDefinition, TestDefinition } from '@/services/definitions';
import {
  configurations, type ConfigurationFields, type ModelOption, sections, type SectionConfiguration,
  type SectionFields, type TestSection,
} from '@/services/sectionConfiguration';

export const errorText = (error: unknown) => error instanceof Error ? error.message : 'The request failed.';

const required = [{ required: true }];
const nameRules = [{ required: true, whitespace: true, max: 160 }];

export function SectionForm({ test, section, onSaved, onClose }: {
  test: TestDefinition;
  section?: TestSection;
  onSaved: (section: TestSection) => void;
  onClose: () => void;
}) {
  const [form] = Form.useForm<SectionFields>();
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState(false);
  const start = Form.useWatch('start_sample', form);
  const end = Form.useWatch('end_sample', form);
  const save = async (values: SectionFields) => {
    setSaving(true);
    setError(undefined);
    try {
      const { position, ...bounds } = values;
      const fields = { ...bounds, position: position ?? section?.position };
      onSaved(await sections.save(test.id, fields, section?.id));
    }
    catch (failure) { setError(errorText(failure)); }
    finally { setSaving(false); }
  };

  return <Modal open title={section ? 'Edit section' : 'New section'} onCancel={onClose}
    okText="Save section" onOk={form.submit} confirmLoading={saving} closable={!saving}
    keyboard={!saving} cancelButtonProps={{ disabled: saving }} mask={{ closable: false }}>
    {error && <Alert type="error" showIcon title={error} />}
    <Form form={form} layout="vertical" initialValues={section ?? { start_sample: 0 }} disabled={saving} onFinish={save}>
      <Form.Item name="name" label="Section name" rules={nameRules}><Input /></Form.Item>
      <Row gutter={12}>
        <Col span={12}><Form.Item name="start_sample" label="Start sample" rules={required}>
          <InputNumber min={0} max={Number.MAX_SAFE_INTEGER} precision={0} style={{ width: '100%' }} />
        </Form.Item></Col>
        <Col span={12}><Form.Item name="end_sample" label="End sample (exclusive)" dependencies={['start_sample']} rules={[
          ...required, ({ getFieldValue }) => ({
            validator: (_, value) => value == null || value > getFieldValue('start_sample')
              ? Promise.resolve() : Promise.reject(new Error('End sample must be greater than start sample.')),
          }),
        ]}><InputNumber min={1} max={Number.MAX_SAFE_INTEGER} precision={0} style={{ width: '100%' }} /></Form.Item></Col>
      </Row>
      <Form.Item name="position" label="Position (starts at 0)" extra={!section && 'Leave blank to append a new section.'}>
        <InputNumber min={0} precision={0} />
      </Form.Item>
      {typeof start === 'number' && typeof end === 'number' && end > start && <Typography.Text type="secondary">
        Duration at {test.sample_rate_hz} Hz: {Number(((end - start) / test.sample_rate_hz).toPrecision(6))} s
      </Typography.Text>}
    </Form>
  </Modal>;
}

type ConfigFormValues = Omit<ConfigurationFields, 'inputs' | 'inference_params'> & {
  signals: string[];
  reconstruction_repeats: number;
};

export function ConfigurationForm({ section, config, models, signals, editable, onSaved, onClose }: {
  section: TestSection;
  config?: SectionConfiguration;
  models: ModelOption[];
  signals: SignalDefinition[];
  editable: boolean;
  onSaved: () => void;
  onClose: () => void;
}) {
  const [form] = Form.useForm<ConfigFormValues>();
  const [error, setError] = useState<string>();
  const [saving, setSaving] = useState(false);
  const modelId = Form.useWatch('model_version', form);
  const choices = useMemo(() => models.map<{ value: string; label: string; disabled?: boolean }>((model) => ({
    value: model.id, label: `${model.display_name || model.algorithm_name} v${model.version} (${model.features.join(', ')})`,
  })).concat(config && !models.some((model) => model.id === config.model_version)
    ? [{ value: config.model_version, label: `${config.model_label} (current version)`, disabled: true }] : []), [models, config]);
  const selected = modelId ?? config?.model_version;
  const features = models.find((model) => model.id === selected)?.features
    ?? (config && config.model_version === selected ? config.model_features : []);
  const initialValues = config && {
    ...config,
    reconstruction_repeats: config.inference_params.reconstruction_repeats,
    signals: config.model_features.map((feature) => config.inputs.find((input) => input.feature_name === feature)?.signal),
  };

  const save = async ({ reconstruction_repeats, signals: bindings, ...values }: ConfigFormValues) => {
    setSaving(true);
    setError(undefined);
    try {
      await configurations.save(section.id, {
        ...values, inference_params: { reconstruction_repeats },
        inputs: features.map((feature, index) => ({ feature_name: feature, signal: bindings[index] })),
      }, config?.id);
      onSaved();
    } catch (failure) { setError(errorText(failure)); }
    finally { setSaving(false); }
  };

  return <Modal open title={editable ? (config ? 'Edit model configuration' : 'New model configuration') : 'Model configuration'}
    onCancel={onClose} onOk={form.submit} okText="Save configuration" confirmLoading={saving}
    closable={!saving} keyboard={!saving} cancelText={editable ? 'Cancel' : 'Close'} cancelButtonProps={{ disabled: saving }}
    footer={editable ? undefined : (_, { CancelBtn }) => <CancelBtn />} mask={{ closable: false }}>
    {error && <Alert type="error" showIcon title={error} />}
    <Form form={form} layout="vertical" initialValues={initialValues} disabled={!editable || saving} onFinish={editable ? save : undefined}>
      <Form.Item name="name" label="Configuration name" rules={nameRules}><Input /></Form.Item>
      <Form.Item name="model_version" label="Model version" rules={required}
        extra={editable ? 'Choose a ready version and map its inputs to signals from this test.' : undefined}>
        <Select options={choices} showSearch optionFilterProp="label" placeholder="Select a ready model"
          onChange={() => { form.setFieldValue('signals', []); setError(undefined); }} />
      </Form.Item>
      {editable && config && selected && selected !== config.model_version && <Alert type="info" showIcon
        title="Map the inputs for this version. Existing reports still reference the original model."
        style={{ marginBottom: 16 }} />}
      <Row gutter={12}>
        <Col span={12}><Form.Item name="threshold" label="Warning threshold" rules={required}>
          <InputNumber min={0} style={{ width: '100%' }} />
        </Form.Item></Col>
        <Col span={12}><Form.Item name="critical_threshold" label="Critical threshold" dependencies={['threshold']} rules={[
          ...required, ({ getFieldValue }) => ({
            validator: (_, value) => value == null || value >= getFieldValue('threshold')
              ? Promise.resolve() : Promise.reject(new Error('Critical threshold must be at least the warning threshold.')),
          }),
        ]}><InputNumber min={0} style={{ width: '100%' }} /></Form.Item></Col>
        <Col span={12}><Form.Item name="stride" label="Stride (processed samples)" rules={required}>
          <InputNumber min={1} precision={0} style={{ width: '100%' }} />
        </Form.Item></Col>
        <Col span={12}><Form.Item name="batch_size" label="Inference batch size" rules={required}>
          <InputNumber min={1} precision={0} style={{ width: '100%' }} />
        </Form.Item></Col>
      </Row>
      <Form.Item name="reconstruction_repeats" label="Reconstruction repeats" rules={required}>
        <InputNumber min={1} precision={0} />
      </Form.Item>
      {features.map((feature, index) => {
        const bound = config?.inputs.find((input) => input.feature_name === feature);
        const options = signals.map((signal) => ({ value: signal.id, label: signal.name }));
        if (bound && !options.some((option) => option.value === bound.signal)) {
          options.push({ value: bound.signal, label: bound.signal_name ?? bound.signal });
        }
        return <Form.Item key={feature} name={['signals', index]} label={`Signal for ${feature}`} rules={required}>
          <Select options={options} showSearch optionFilterProp="label" placeholder="Select a test signal" />
        </Form.Item>;
      })}
    </Form>
  </Modal>;
}
