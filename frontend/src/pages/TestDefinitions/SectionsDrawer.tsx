import { ArrowDownOutlined, ArrowUpOutlined, HolderOutlined } from '@ant-design/icons';
import { Alert, Button, Card, Divider, Drawer, Empty, List, Modal, Popconfirm, Space, Spin, Tag, theme, Typography } from 'antd';
import { useEffect, useMemo, useRef, useState } from 'react';
import SignalChart from '@/components/SignalChart';
import '@/components/SignalChart/style.css';
import { type CurrentUser, hasPermission } from '@/services/auth';
import { ApiError } from '@/services/client';
import type { SignalDefinition, TestDefinition } from '@/services/definitions';
import {
  configurations, type ModelOption, modelOptions, type SectionConfiguration, sections, signalOptions, type TestSection,
} from '@/services/sectionConfiguration';
import { type SignalTraceData, testRuns } from '@/services/testRuns';
import { ConfigurationForm, errorText, SectionForm } from './SectionForms';
import './sectionsDrawer.css';

function ReferencePreview({ test, items }: { test: TestDefinition; items: TestSection[] }) {
  const [reference, setReference] = useState<{ rate: number; signals: SignalTraceData[] }>();
  const [error, setError] = useState<string>();
  const [loading, setLoading] = useState(true);
  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    setLoading(true);
    setError(undefined);
    setReference(undefined);
    async function load() {
      try {
        const { results: [run] } = await testRuns.list(test.id, signal);
        if (!run) return;
        const summaries = await testRuns.signals(run.id, signal);
        const signals = await Promise.all(summaries.filter((trace) => trace.sample_count > 0)
          .map(async (summary) => {
            const trace = await testRuns.signalSamples(run.id, summary.id, signal);
            if (!Array.isArray(trace?.samples) || trace.samples.length !== summary.sample_count ||
              !trace.samples.every(Number.isFinite)) {
              throw new Error(`Incomplete or invalid samples for ${summary.name}.`);
            }
            return trace;
          }));
        if (!signal.aborted) setReference({ rate: run.sample_rate_hz, signals });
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
        {reference.rate !== test.sample_rate_hz && <Alert type="warning"
          title="This recording uses a different sample rate from the test definition." />}
        <div style={{ height: 400 }}>
          <SignalChart key={test.id} signals={reference.signals} sampleRate={reference.rate} testName={test.name} sections={bands}
            showSectionTimeline allowFullscreen showTestName={false} showDrawingTools={false} showTimeRange={false} />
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
  const [draft, setDraft] = useState<{ previous: string[]; order: string[] }>();
  const [confirmClose, setConfirmClose] = useState(false);
  const [savingOrder, setSavingOrder] = useState(false);
  const [removing, setRemoving] = useState(false);
  const [orderError, setOrderError] = useState<{ message: string; conflict: boolean }>();
  const [dropTarget, setDropTarget] = useState<{ id: string; after: boolean }>();
  const dragged = useRef<string | undefined>(undefined);
  const discardOnRefresh = useRef(false);
  const { token } = theme.useToken();
  const savedOrder = items.map((item) => item.id);
  const staleDraft = !!draft && (draft.previous.length !== savedOrder.length ||
    draft.previous.some((id, index) => id !== savedOrder[index]));
  const byId = new Map(items.map((item) => [item.id, item]));
  const visibleItems = draft && !staleDraft ? draft.order.flatMap((id) => byId.get(id) ?? []) : items;
  const canReorder = canEdit && !loading && !savingOrder && !removing && !staleDraft && !orderError?.conflict && visibleItems.length > 1;
  const sectionActionsDisabled = !!draft || loading || removing;
  const selected = items.find((item) => item.id === selectedId);

  useEffect(() => {
    const controller = new AbortController();
    const signal = controller.signal;
    sections.orderSnapshot(test.id, signal)
      .then((data) => {
        if (signal.aborted) return;
        setItems(data);
        if (discardOnRefresh.current) {
          discardOnRefresh.current = false;
          setDraft(undefined);
          setOrderError(undefined);
        }
      })
      .catch((failure: unknown) => {
        if (signal.aborted) return;
        discardOnRefresh.current = false;
        setError(errorText(failure));
      })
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
    setRemoving(true);
    try {
      await sections.remove(id);
      if (selectedId === id) setSelectedId(undefined);
      refresh();
    } catch (failure) { setError(errorText(failure)); }
    finally { setRemoving(false); }
  };

  const move = (from: string, to: string) => {
    if (!canReorder || from === to) return;
    setOrderError(undefined);
    setDraft((current) => {
      const previous = current?.previous ?? savedOrder;
      const order = [...(current?.order ?? previous)];
      const source = order.indexOf(from);
      const target = order.indexOf(to);
      if (source < 0 || target < 0) return current;
      order.splice(source, 1);
      order.splice(target, 0, from);
      return order.every((id, index) => id === previous[index]) ? undefined : { previous, order };
    });
  };
  const clearDrag = () => {
    dragged.current = undefined;
    setDropTarget(undefined);
  };
  const discardOrder = () => {
    setDraft(undefined);
    if (!orderError?.conflict) setOrderError(undefined);
  };
  const saveOrder = async () => {
    if (!draft || !canReorder) return;
    setSavingOrder(true);
    setOrderError(undefined);
    try {
      setItems(await sections.reorder(test.id, draft.previous, draft.order));
      setDraft(undefined);
      refresh();
    } catch (failure) {
      setOrderError({ message: errorText(failure), conflict: failure instanceof ApiError && failure.status === 409 });
    }
    finally { setSavingOrder(false); }
  };

  return <Drawer open onClose={() => {
    if (savingOrder || confirmClose) return;
    if (draft) setConfirmClose(true);
    else onClose();
  }} keyboard={!savingOrder && !confirmClose}
    closable={!savingOrder} mask={{ closable: !savingOrder }} title={`Test sections: ${test.name}`} size="large">
    <Space vertical size="middle" style={{ width: '100%' }}>
      {error && <Alert type="error" showIcon title={error} />}
      <Card title={`Sections · ${test.sample_rate_hz} Hz`} extra={canAdd &&
        <Button type="primary" disabled={sectionActionsDisabled} onClick={() => setEditing('new')}>New section</Button>}>
        {canEdit && visibleItems.length > 1 && <Typography.Text type="secondary">
          Drag sections by their handles or use the arrow buttons to reorder.
        </Typography.Text>}
        {(orderError || staleDraft) && <Alert type="error" showIcon
          title={staleDraft ? 'The section list has changed. Reload the sections before reordering.' : orderError?.message}
          action={<Button size="small" loading={loading} onClick={() => {
            discardOnRefresh.current = true;
            refresh();
          }}>Reload sections</Button>} />}
        <List className="test-section-list" rowKey="id" loading={loading} dataSource={visibleItems}
          locale={{ emptyText: 'No sections defined' }} renderItem={(item, index) =>
          <List.Item
            className="test-section-row"
            style={dropTarget?.id === item.id ? {
              boxShadow: `inset 0 ${dropTarget.after ? '-2px' : '2px'} 0 ${token.colorPrimary}`,
            } : undefined}
            onDragOver={(event) => {
              if (!canReorder || !dragged.current) return;
              event.preventDefault();
              if (dragged.current === item.id) { setDropTarget(undefined); return; }
              event.dataTransfer.dropEffect = 'move';
              const after = visibleItems.findIndex((section) => section.id === dragged.current) < index;
              setDropTarget((target) => target?.id === item.id ? target : { id: item.id, after });
            }}
            onDragLeave={(event) => {
              if (!(event.relatedTarget instanceof Node) || !event.currentTarget.contains(event.relatedTarget)) {
                setDropTarget((target) => target?.id === item.id ? undefined : target);
              }
            }}
            onDrop={(event) => {
              if (!dragged.current) return;
              event.preventDefault();
              move(dragged.current, item.id);
              clearDrag();
            }}>
            <div className="test-section-reorder">{canEdit && visibleItems.length > 1 && <Space size={2}>
              <span draggable={canReorder} aria-hidden="true" title={`Drag ${item.name}`}
                style={{ cursor: canReorder ? 'grab' : 'default', display: 'inline-flex', padding: 6 }}
                onDragStart={(event) => {
                  dragged.current = item.id;
                  event.dataTransfer.effectAllowed = 'move';
                  event.dataTransfer.setData('text/plain', item.name);
                }} onDragEnd={clearDrag}><HolderOutlined /></span>
              <Button size="small" type="text" icon={<ArrowUpOutlined />} aria-label={`Move ${item.name} up`}
                disabled={!canReorder || index === 0} onClick={() => move(item.id, visibleItems[index - 1].id)} />
              <Button size="small" type="text" icon={<ArrowDownOutlined />} aria-label={`Move ${item.name} down`}
                disabled={!canReorder || index === visibleItems.length - 1} onClick={() => move(item.id, visibleItems[index + 1].id)} />
            </Space>}</div>
            <div className="test-section-details">
              <div className="test-section-heading">
                {canReadConfig ? <Button className="test-section-name" type="link" size="small"
                  aria-pressed={selectedId === item.id} onClick={() => setSelectedId(item.id)}>{item.name}</Button> :
                  <Typography.Text className="test-section-name" strong>{item.name}</Typography.Text>}
                <Tag className="test-section-count">
                  {item.configuration_count} {item.configuration_count === 1 ? 'configuration' : 'configurations'}
                </Tag>
              </div>
              <Typography.Text type="secondary" className="test-section-metadata">
                {`Position ${draft && !staleDraft ? index : item.position} · Samples [${item.start_sample}, ${item.end_sample})`}
              </Typography.Text>
            </div>
            <div className="test-section-actions">
              {canEdit && <Button size="small" type="link" disabled={sectionActionsDisabled}
                onClick={() => setEditing(item)}>Edit section</Button>}
              {canDelete && <Popconfirm disabled={sectionActionsDisabled} title={`Delete ${item.name}?`} onConfirm={() => remove(item.id)}>
                <Button danger size="small" type="link" disabled={sectionActionsDisabled}>Delete</Button>
              </Popconfirm>}
            </div>
          </List.Item>
        } />
        {draft && <Space>
          <Button type="primary" loading={savingOrder} disabled={!canReorder} onClick={saveOrder}>Save order</Button>
          <Button disabled={savingOrder} onClick={discardOrder}>Cancel changes</Button>
        </Space>}
      </Card>
      {canReadConfig && (selected ?
        <ConfigurationsPanel key={selected.id} test={test} section={selected} user={user} onChanged={refresh} /> :
        <Typography.Text type="secondary">Select a section to see its model configurations.</Typography.Text>)}
      {hasPermission(user, 'devices.view_testrun') && <><Divider style={{ margin: 0 }} />
        <ReferencePreview test={test} items={items} />
      </>}
    </Space>
    {confirmClose && <Modal open title="Discard the unsaved section order?" okText="Discard and close"
      cancelText="Keep editing" okButtonProps={{ danger: true }}
      onOk={() => { setConfirmClose(false); onClose(); }} onCancel={() => setConfirmClose(false)}>
      Your changes have not been saved.
    </Modal>}
    {editing && <SectionForm test={test} section={editing === 'new' ? undefined : editing}
      onClose={() => setEditing(undefined)} onSaved={(saved) => {
        setEditing(undefined);
        setSelectedId(saved.id);
        refresh();
      }} />}
  </Drawer>;
}
