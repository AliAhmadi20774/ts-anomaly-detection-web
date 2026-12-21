import { MoreOutlined, PlusOutlined } from '@ant-design/icons';
import type { ActionType, ProColumns } from '@ant-design/pro-components';
import { ModalForm, PageContainer, ProFormSelect, ProFormText, ProTable } from '@ant-design/pro-components';
import { useModel, useSearchParams } from '@umijs/max';
import { Alert, App, Button, Dropdown, Space, Typography } from 'antd';
import { useEffect, useRef, useState } from 'react';
import { FilterSearch, FilterSelect, ListFilters, listPagination, listTableDefaults, reloadAfterListDelete } from '@/components/ListFilters';
import { hasPermission } from '@/services/auth';
import { type DeviceType, type SignalDefinition, type SignalDefinitionInput, type TestDefinition, signalDefinitions, testOptions } from '@/services/definitions';
import { listAll } from '@/services/sectionConfiguration';

export default function SignalDefinitionsPage() {
  const { initialState } = useModel('@@initialState');
  const { message, modal } = App.useApp();
  const actionRef = useRef<ActionType | undefined>(undefined);
  const [editing, setEditing] = useState<SignalDefinition>();
  const [open, setOpen] = useState(false);
  const [loadError, setLoadError] = useState<string>();
  const [filters, setFilters] = useSearchParams();
  const device = filters.get('device_type') || undefined;
  const test = filters.get('test') || undefined;
  const [name, setName] = useState('');
  const [devices, setDevices] = useState<DeviceType[]>([]);
  const [tests, setTests] = useState<TestDefinition[]>([]);
  const [loadingTests, setLoadingTests] = useState(false);
  const [deviceError, setDeviceError] = useState<string>();
  const [testError, setTestError] = useState<string>();
  const user = initialState?.currentUser;
  const canViewDevices = hasPermission(user, 'devices.view_devicetype');
  const canViewParents = hasPermission(user, 'devices.view_testdefinition');
  const canAdd = hasPermission(user, 'devices.add_signaldefinition') && canViewParents;
  const canChange = hasPermission(user, 'devices.change_signaldefinition');
  const canDelete = hasPermission(user, 'devices.delete_signaldefinition');

  const changeScope = (deviceType?: string, testId?: string) => {
    const next = new URLSearchParams(filters);
    if (deviceType) next.set('device_type', deviceType);
    else next.delete('device_type');
    if (testId) next.set('test', testId);
    else next.delete('test');
    setFilters(next, { replace: true });
  };

  useEffect(() => {
    if (!canViewDevices) return;
    const controller = new AbortController();
    listAll<DeviceType>('/device-types/', {}, controller.signal).then(setDevices).catch(() => {
      if (!controller.signal.aborted) setDeviceError('Could not load device types.');
    });
    return () => controller.abort();
  }, [canViewDevices]);

  useEffect(() => {
    setTestError(undefined);
    setTests([]);
    if (!canViewParents || (canViewDevices && !device)) {
      setLoadingTests(false);
      return;
    }
    const controller = new AbortController();
    setLoadingTests(true);
    listAll<TestDefinition>('/test-definitions/', device ? { device_type: device } : {}, controller.signal)
      .then((items) => { if (!controller.signal.aborted) setTests(items); })
      .catch(() => { if (!controller.signal.aborted) setTestError('Could not load tests.'); })
      .finally(() => { if (!controller.signal.aborted) setLoadingTests(false); });
    return () => controller.abort();
  }, [canViewDevices, canViewParents, device]);

  const testChoices = tests.filter((item) => !device || item.device_type === device);
  const selectedTest = testChoices.find((item) => item.id === test);
  const selectedPath = selectedTest ? `${selectedTest.device_type_name} / ${selectedTest.name}` : undefined;

  const remove = async (record: SignalDefinition) => {
    try {
      await signalDefinitions.remove(record.id);
      message.success('Signal definition deleted.');
      reloadAfterListDelete(actionRef.current);
    } catch (error) {
      message.error(error instanceof Error ? error.message : 'Delete failed.');
    }
  };

  const columns: ProColumns<SignalDefinition>[] = [
    { title: 'Device type', dataIndex: 'device_type_name', ellipsis: true, hideInTable: Boolean(selectedPath) },
    { title: 'Test', dataIndex: 'test_name', ellipsis: true, hideInTable: Boolean(selectedPath) },
    { title: 'Signal name', dataIndex: 'name', ellipsis: true },
    {
      title: 'Actions', valueType: 'option', width: 112,
      hideInTable: !canChange && !canDelete,
      render: (_, record) => (
        <Space>
          {canChange && <Button type="link" size="small" onClick={() => {
            setEditing(record); setOpen(true);
          }}>Edit</Button>}
          {canDelete && <Dropdown trigger={['click']} menu={{
            items: [{ key: 'delete', label: 'Delete', danger: true }],
            onClick: () => modal.confirm({
              title: 'Delete signal definition?', content: record.name,
              onOk: () => remove(record), okText: 'Delete', okButtonProps: { danger: true },
            }),
          }}
          >
            <Button aria-label={`More actions for ${record.name}`} type="text" size="small" icon={<MoreOutlined />} />
          </Dropdown>}
        </Space>
      ),
    },
  ];

  return (
    <PageContainer title="Signal definitions" subTitle="Define the signals available within each test.">
      {[deviceError, testError, loadError].filter(Boolean).map((error) => (
        <Alert key={error} type="error" showIcon title={error} style={{ marginBottom: 16 }} />
      ))}
      <ProTable<SignalDefinition>
        actionRef={actionRef} columns={columns} rowKey="id"
        {...listTableDefaults}
        params={{ device_type: device, test, name: name.trim() || undefined }}
        headerTitle={<Space orientation="vertical" align="start"><ListFilters>
          <FilterSearch label="Search signal name" value={name} onChange={setName} />
          {canViewDevices && <FilterSelect aria-label="Device type" placeholder="All device types" value={device}
            options={devices.map((item) => ({ value: item.id, label: item.name }))}
            onChange={(value: string | undefined) => changeScope(value)} />}
          {canViewParents && <FilterSelect aria-label="Test" placeholder={canViewDevices && !device ? 'Select a device first' : 'All tests'}
            value={test}
            disabled={canViewDevices && !device} loading={loadingTests}
            options={testChoices.map((item) => ({ value: item.id, label: device ? item.name : `${item.device_type_name} / ${item.name}` }))}
            onChange={(value: string | undefined) => changeScope(device, value)} />}
        </ListFilters>{selectedPath && <Typography.Text type="secondary">{selectedPath}</Typography.Text>}</Space>}
        pagination={listPagination}
        scroll={{ x: selectedPath ? 320 : 680 }}
        request={async (params) => {
          setLoadError(undefined);
          const result = await signalDefinitions.list({
            page: params.current, page_size: params.pageSize, name: params.name,
            device_type: params.device_type, test: params.test,
          });
          return { data: result.results, success: true, total: result.count };
        }}
        onRequestError={(error) => setLoadError(error.message)}
        toolBarRender={() => canAdd ? [
          <Button key="create" type="primary" icon={<PlusOutlined />} onClick={() => {
            setEditing(undefined); setOpen(true);
          }}>New signal</Button>,
        ] : []}
      />
      {open && <ModalForm<SignalDefinitionInput>
        title={editing ? 'Edit signal definition' : 'New signal definition'}
        open={open} onOpenChange={setOpen} initialValues={editing ?? { test }}
        modalProps={{ destroyOnHidden: true }}
        submitter={{ searchConfig: { submitText: 'Save', resetText: 'Cancel' } }}
        onFinish={async (values) => {
          try {
            if (editing) await signalDefinitions.update(editing.id, values);
            else await signalDefinitions.create(values);
            message.success('Signal definition saved.');
            void actionRef.current?.reload();
            return true;
          } catch (error) {
            message.error(error instanceof Error ? error.message : 'Save failed.');
            return false;
          }
        }}
      >
        <ProFormText name="name" label="Name" fieldProps={{ 'aria-label': 'Name' }} rules={[
          { required: true, whitespace: true, message: 'Enter a name.' },
        ]} />
        <ProFormSelect name="test" label="Test" debounceTime={300}
          rules={[{ required: true, message: 'Select a test.' }]}
          fieldProps={{ 'aria-label': 'Test', showSearch: true, filterOption: false, disabled: !canViewParents }}
          request={({ keyWords }) => {
            const selected = editing ? {
              value: editing.test, label: `${editing.device_type_name} / ${editing.test_name}`,
            } : selectedTest && selectedPath ? { value: selectedTest.id, label: selectedPath } : undefined;
            return canViewParents ? testOptions(keyWords, selected)
              : Promise.resolve(selected ? [selected] : []);
          }}
        />
      </ModalForm>}
    </PageContainer>
  );
}
