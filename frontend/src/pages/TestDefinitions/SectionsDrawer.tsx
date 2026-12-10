import { Alert, Button, Card, Divider, Drawer, Empty, List, Popconfirm, Space, Spin, Tag, Typography } from 'antd';
import { useEffect, useMemo, useState } from 'react';
import SignalChart from '@/components/SignalChart';
import '@/components/SignalChart/style.css';
import { type CurrentUser, hasPermission } from '@/services/auth';
import type { SignalDefinition, TestDefinition } from '@/services/definitions';
import {
  configurations, type ModelOption, modelOptions, type SectionConfiguration, sections, signalOptions, type TestSection,
} from '@/services/sectionConfiguration';
import { type SignalTraceData, testRuns } from '@/services/testRuns';
import { ConfigurationForm, errorText, SectionForm } from './SectionForms';

function ReferencePreview({ test, items }: { test: TestDefinition; items: TestSection[] }) {
  const [reference, setReference] = useState<{ rate: number; serial: string; signals: SignalTraceData[] }>();
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    async function load() {
      try {
        const { results: [run] } = await testRuns.list(test.id, signal);
        if (!run) return;
        const summaries = await testRuns.signals(run.id, signal);
        const signals = await Promise.all(summaries.filter((trace) => trace.sample_count > 0)
          .map((trace) => testRuns.signalSamples(run.id, trace.id, signal)));
        if (!signal.aborted) setReference({ rate: run.sample_rate_hz, serial: run.device_serial_number, signals });
      } catch (failure) { if (!signal.aborted) setError(errorText(failure)); }
      finally { if (!signal.aborted) setLoading(false); }
    }
    void load();
    return () => controller.abort();
  }, [test.id]);

  const bands = useMemo(() => {
    if (!reference) return [];
    return items.map((item) => ({
      id: item.id, name: item.name, startTime: item.start_sample / reference.rate,
      endTime: item.end_sample / reference.rate, anomalyRanges: [],
    }));
  }, [items, reference]);

  return <Card title="Reference signal preview">
    {loading ? <Spin /> : error ? <Alert type="error" title={error} /> : reference?.signals.length ?
      <Space vertical size="small" style={{ width: '100%' }}>
        <Typography.Text type="secondary">Serial {reference.serial} · {reference.rate} Hz</Typography.Text>
        {reference.rate !== test.sample_rate_hz && <Alert type="warning"
          title="This recording uses a different sample rate from the test definition." />}
        <div style={{ height: 400 }}>
          <SignalChart signals={reference.signals} sampleRate={reference.rate} testName={test.name} sections={bands} showSectionTimeline />
        </div>
      </Space> : <Empty description="The latest recorded test has no signals to preview." />}
  </Card>;
}

function ConfigurationsPanel({ test, section, user, onChanged }: {
  test: TestDefinition;
  section: TestSection;
  user: CurrentUser | undefined;
  onChanged: () => void;
}) {
  const canChooseInputs = hasPermission(user, 'algorithms.view_modelversion') && hasPermission(user, 'devices.view_signaldefinition');
  const canAdd = canChooseInputs && hasPermission(user, 'algorithms.add_sectionmodelconfig');
  const canEdit = canChooseInputs && hasPermission(user, 'algorithms.change_sectionmodelconfig');
  const canDelete = hasPermission(user, 'algorithms.delete_sectionmodelconfig');
  const [items, setItems] = useState<SectionConfiguration[]>([]);
  const [models, setModels] = useState<ModelOption[]>([]);
  const [signals, setSignals] = useState<SignalDefinition[]>([]);
  const [loading, setLoading] = useState(true);
  const [optionsLoading, setOptionsLoading] = useState(canAdd || canEdit);
  const [error, setError] = useState<string>();
  const [optionsError, setOptionsError] = useState<string>();
  const [editing, setEditing] = useState<SectionConfiguration | 'new'>();
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    configurations.list(section.id, signal)
      .then((data) => { if (!signal.aborted) setItems(data); })
      .catch((failure: unknown) => { if (!signal.aborted) setError(errorText(failure)); })
      .finally(() => { if (!signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [section.id, revision]);

  useEffect(() => {
    if (!canAdd && !canEdit) return;
    const controller = new AbortController();
    const signal = controller.signal;
    Promise.all([modelOptions(signal), signalOptions(test.id, signal)])
      .then(([versions, definitions]) => {
        if (!signal.aborted) { setModels(versions); setSignals(definitions); }
      })
      .catch((failure: unknown) => { if (!signal.aborted) setOptionsError(errorText(failure)); })
      .finally(() => { if (!signal.aborted) setOptionsLoading(false); });
    return () => controller.abort();
  }, [canAdd, canEdit, test.id]);

  const refresh = () => {
    setEditing(undefined);
    setLoading(true);
    setError(undefined);
    setRevision((value) => value + 1);
    onChanged();
  };
  const remove = async (id: string) => {
    setError(undefined);
    try { await configurations.remove(id); refresh(); }
    catch (failure) { setError(errorText(failure)); }
  };
  const optionsReady = !optionsLoading && !optionsError;
  return <Card title={`Model configurations for ${section.name}`} extra={canAdd &&
    <Button type="primary" onClick={() => setEditing('new')}
      disabled={!optionsReady || !models.length || !signals.length}>Add configuration</Button>}>
    {error && <Alert type="error" showIcon title={error} />}
    {optionsError && <Alert type="error" showIcon title={optionsError} />}
    {canAdd && optionsReady && (!models.length || !signals.length) && <Alert type="info" showIcon
      title={!models.length ? 'Register a model with weights and a preprocessing window first.' : 'Define signals for this test first.'} />}
    <List loading={loading} dataSource={items} locale={{ emptyText: 'No configurations' }} renderItem={(item) =>
      <List.Item actions={[
        <Button key="details" type="link" onClick={() => setEditing(item)}>{canEdit && optionsReady ? 'Edit' : 'View'} configuration</Button>,
        ...(canDelete ? [<Popconfirm key="remove" title={`Delete ${item.name}?`} onConfirm={() => remove(item.id)}>
          <Button danger type="link">Delete</Button>
        </Popconfirm>] : []),
      ]}>
        <List.Item.Meta title={item.name} description={`${item.model_label} · Warning: ${item.threshold} · Critical: ${item.critical_threshold}`} />
      </List.Item>
    } />
    {editing && <ConfigurationForm section={section} config={editing === 'new' ? undefined : editing}
      models={models} signals={signals} editable={optionsReady && (editing === 'new' ? canAdd : canEdit)}
      onSaved={refresh} onClose={() => setEditing(undefined)} />}
  </Card>;
}

export default function SectionsDrawer({ test, user, onClose }: {
  test: TestDefinition;
  user: CurrentUser | undefined;
  onClose: () => void;
}) {
  const canAdd = hasPermission(user, 'algorithms.add_testsection');
  const canEdit = hasPermission(user, 'algorithms.change_testsection');
  const canDelete = hasPermission(user, 'algorithms.delete_testsection');
  const canReadConfig = hasPermission(user, 'algorithms.view_sectionmodelconfig') &&
    hasPermission(user, 'algorithms.view_sectionmodelinput');
  const [items, setItems] = useState<TestSection[]>([]);
  const [selectedId, setSelectedId] = useState<string>();
  const [editing, setEditing] = useState<TestSection | 'new'>();
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(true);
  const [revision, setRevision] = useState(0);
  const selected = items.find((item) => item.id === selectedId);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    sections.list(test.id, signal)
      .then((data) => { if (!signal.aborted) setItems(data); })
      .catch((failure: unknown) => { if (!signal.aborted) setError(errorText(failure)); })
      .finally(() => { if (!signal.aborted) setLoading(false); });
    return () => controller.abort();
  }, [test.id, revision]);

  const refresh = () => {
    setLoading(true);
    setError(undefined);
    setRevision((value) => value + 1);
  };
  const remove = async (id: string) => {
    setError(undefined);
    try {
      await sections.remove(id);
      if (selectedId === id) setSelectedId(undefined);
      refresh();
    } catch (failure) { setError(errorText(failure)); }
  };

  return <Drawer open onClose={onClose} title={`Test sections: ${test.name}`} size="large">
    <Space vertical size="middle" style={{ width: '100%' }}>
      {error && <Alert type="error" showIcon title={error} />}
      <Card title={`Sections · ${test.sample_rate_hz} Hz`} extra={canAdd &&
        <Button type="primary" onClick={() => setEditing('new')}>New section</Button>}>
        <List loading={loading} dataSource={items} locale={{ emptyText: 'No sections defined' }} renderItem={(item) =>
          <List.Item actions={[
            ...(canEdit ? [<Button key="edit" type="link" onClick={() => setEditing(item)}>Edit section</Button>] : []),
            ...(canDelete ? [<Popconfirm key="remove" title={`Delete ${item.name}?`} onConfirm={() => remove(item.id)}>
              <Button danger type="link">Delete</Button>
            </Popconfirm>] : []),
          ]}>
            <List.Item.Meta title={canReadConfig ?
              <Button type={selectedId === item.id ? 'primary' : 'link'} aria-pressed={selectedId === item.id}
                onClick={() => setSelectedId(item.id)}>{item.name}</Button> : item.name}
              description={`Position ${item.position} · Samples [${item.start_sample}, ${item.end_sample})`} />
            <Tag>{item.configuration_count} {item.configuration_count === 1 ? 'configuration' : 'configurations'}</Tag>
          </List.Item>
        } />
      </Card>
      {canReadConfig && (selected ?
        <ConfigurationsPanel key={selected.id} test={test} section={selected} user={user} onChanged={refresh} /> :
        <Typography.Text type="secondary">Select a section to see its model configurations.</Typography.Text>)}
      {hasPermission(user, 'devices.view_testrun') && <><Divider style={{ margin: 0 }} />
        <ReferencePreview test={test} items={items} />
      </>}
    </Space>
    {editing && <SectionForm test={test} section={editing === 'new' ? undefined : editing}
      onClose={() => setEditing(undefined)} onSaved={(saved) => {
        setEditing(undefined);
        setSelectedId(saved.id);
        refresh();
      }} />}
  </Drawer>;
}
