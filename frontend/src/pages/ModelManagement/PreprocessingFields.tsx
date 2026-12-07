import { Button, Card, Checkbox, Col, Form, Input, InputNumber, Row, Select, Space, Typography } from 'antd';
import type { PreprocessingStep } from '@/services/modelManagement';

type StepKind = 'window' | 'resample' | 'standardize' | 'minmax';

export type StepDraft = {
  kind: StepKind;
  size?: number;
  tail?: 'drop' | 'reject';
  method?: 'mean' | 'min' | 'max';
  mean?: string;
  scale?: string;
  offset?: string;
  lower?: number;
  upper?: number;
  clip?: boolean;
};

const kinds = [
  { value: 'window', label: 'Windowing' },
  { value: 'resample', label: 'Resampling' },
  { value: 'standardize', label: 'Standardization' },
  { value: 'minmax', label: 'Min-max scaling' },
];
const required = [{ required: true }];
const fullWidth = { width: '100%' };

function coefficients(value: string | undefined, count: number, label: string, minimum?: number) {
  const items = (value ?? '').split(',').map((token) => token.trim());
  const numbers = items.map(Number);
  if (items.length !== count || items.some((item) => !item) || numbers.some((number) => !Number.isFinite(number))) {
    throw new Error(`${label} must contain ${count} finite values in input order.`);
  }
  if (minimum === 0 && numbers.some((number) => number < 0)) throw new Error(`${label} cannot be negative.`);
  return numbers;
}

export function buildPreprocessing(drafts: StepDraft[], featureCount: number): PreprocessingStep[] {
  const windowIndex = drafts.findIndex((step) => step.kind === 'window');
  if (windowIndex < 0 || drafts.filter((step) => step.kind === 'window').length !== 1) {
    throw new Error('Add exactly one windowing step.');
  }
  if (drafts.some((step, index) => step.kind === 'resample' && index > windowIndex)) {
    throw new Error('Move resampling before windowing.');
  }
  return drafts.map((step, index) => {
    const prefix = `Step ${index + 1}`;
    if (step.kind === 'window') {
      const { size, tail } = step;
      if (size === undefined || !Number.isSafeInteger(size) || size < 1 || !tail) {
        throw new Error(`${prefix}: enter a positive window size and choose how to handle the tail.`);
      }
      return { type: 'window', size, tail };
    }
    if (step.kind === 'resample') {
      if (!step.method) throw new Error(`${prefix}: choose a resampling method.`);
      return { type: 'resample', method: step.method };
    }
    if (step.kind === 'standardize') {
      const mean = coefficients(step.mean, featureCount, `${prefix} mean`);
      const scale = coefficients(step.scale, featureCount, `${prefix} scale`);
      if (scale.some((number) => number <= 0)) throw new Error(`${prefix} scale must be positive.`);
      return { type: 'normalize', method: 'standardize', mean, scale };
    }
    const { lower, upper } = step;
    if (typeof lower !== 'number' || typeof upper !== 'number' || !Number.isFinite(lower) || !Number.isFinite(upper)
      || !Number.isFinite(upper - lower) || upper <= lower) {
      throw new Error(`${prefix}: the upper bound must be greater than the lower bound.`);
    }
    return {
      type: 'normalize', method: 'minmax',
      scale: coefficients(step.scale, featureCount, `${prefix} scale`, 0),
      offset: coefficients(step.offset, featureCount, `${prefix} offset`),
      range: [lower, upper], clip: Boolean(step.clip),
    };
  });
}

function StepSettings({ index, kind }: { index: number; kind?: StepKind }) {
  if (kind === 'window') return <Row gutter={12}>
    <Col xs={24} sm={12}><Form.Item name={[index, 'size']} label="Window size (processed samples)" rules={required}>
      <InputNumber min={1} precision={0} style={fullWidth} />
    </Form.Item></Col>
    <Col xs={24} sm={12}><Form.Item name={[index, 'tail']} label="Incomplete tail" rules={required}>
      <Select options={[{ value: 'drop', label: 'Drop remaining samples' }, { value: 'reject', label: 'Reject the section' }]} />
    </Form.Item></Col>
  </Row>;
  if (kind === 'resample') return <Form.Item name={[index, 'method']} label="Resampling method" rules={required}
    extra="The target is the model input rate entered above.">
    <Select options={[{ value: 'mean', label: 'Mean' }, { value: 'min', label: 'Minimum' }, { value: 'max', label: 'Maximum' }]} />
  </Form.Item>;
  if (kind !== 'standardize' && kind !== 'minmax') return null;
  return <>
    <Typography.Paragraph type="secondary">Enter fitted coefficients separated by commas, one per input in training order.</Typography.Paragraph>
    {kind === 'standardize' && <Form.Item name={[index, 'mean']} label="Mean" rules={required}><Input /></Form.Item>}
    <Form.Item name={[index, 'scale']} label="Scale" rules={required}><Input /></Form.Item>
    {kind === 'minmax' && <>
      <Form.Item name={[index, 'offset']} label="Offset" rules={required}><Input /></Form.Item>
      <Row gutter={12}>
        <Col span={12}><Form.Item name={[index, 'lower']} label="Lower bound" rules={required}><InputNumber style={fullWidth} /></Form.Item></Col>
        <Col span={12}><Form.Item name={[index, 'upper']} label="Upper bound" rules={required}><InputNumber style={fullWidth} /></Form.Item></Col>
      </Row>
      <Form.Item name={[index, 'clip']} valuePropName="checked"><Checkbox>Clip values to the fitted range</Checkbox></Form.Item>
    </>}
  </>;
}

export function PreprocessingFields() {
  return <>
    <Typography.Title level={5}>Preprocessing</Typography.Title>
    <Typography.Paragraph type="secondary">
      Match the training order. Include one windowing step and place any resampling before it.
    </Typography.Paragraph>
    <Form.List name="steps">
      {(fields, { add, move, remove }) => <Space vertical style={fullWidth}>
        {fields.map(({ key, name }) => <Card key={key} size="small" title={`Step ${name + 1}`}
          extra={<Space wrap>
            <Button size="small" disabled={name === 0} aria-label={`Move step ${name + 1} up`} onClick={() => move(name, name - 1)}>Up</Button>
            <Button size="small" disabled={name + 1 === fields.length} aria-label={`Move step ${name + 1} down`} onClick={() => move(name, name + 1)}>Down</Button>
            <Button size="small" aria-label={`Remove step ${name + 1}`} onClick={() => remove(name)}>Remove</Button>
          </Space>}>
          <Form.Item name={[name, 'kind']} label={`Step ${name + 1} type`} rules={required}>
            <Select options={kinds} />
          </Form.Item>
          <Form.Item noStyle shouldUpdate>
            {({ getFieldValue }) => <StepSettings index={name} kind={getFieldValue(['steps', name, 'kind'])} />}
          </Form.Item>
        </Card>)}
        <Button onClick={() => add({ kind: 'resample', method: 'mean' })}>Add preprocessing step</Button>
      </Space>}
    </Form.List>
  </>;
}
