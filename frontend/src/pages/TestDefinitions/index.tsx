import { MoreOutlined, PlusOutlined } from '@ant-design/icons';
import type { ActionType, ProColumns } from '@ant-design/pro-components';
import { ModalForm, PageContainer, ProFormSelect, ProFormDigit, ProFormText, ProTable } from '@ant-design/pro-components';
import { Link, useModel } from '@umijs/max';
import { Alert, App, Button, Dropdown, Space } from 'antd';
import { useEffect, useRef, useState } from 'react';
import { FilterSearch, FilterSelect, ListFilters, listPagination, listTableDefaults, reloadAfterListDelete } from '@/components/ListFilters';
import { hasPermission } from '@/services/auth';
import { type DeviceType, type TestDefinition, type TestDefinitionInput, deviceOptions, testDefinitions } from '@/services/definitions';
import { listAll } from '@/services/sectionConfiguration';
import SectionsDrawer from './SectionsDrawer';

export default function TestDefinitionsPage() {
  const { initialState } = useModel('@@initialState');
  const { message, modal } = App.useApp();
  const actionRef = useRef<ActionType | undefined>(undefined);
  const [editing, setEditing] = useState<TestDefinition>();
  const [sectionTest, setSectionTest] = useState<TestDefinition>();
  const [open, setOpen] = useState(false);
  const [loadError, setLoadError] = useState<string>();
  const [deviceError, setDeviceError] = useState<string>();
  const [devices, setDevices] = useState<DeviceType[]>([]);
  const [device, setDevice] = useState<string>();
  const [name, setName] = useState('');
  const user = initialState?.currentUser;
  const canViewParents = hasPermission(user, 'devices.view_devicetype');
  const canAdd = hasPermission(user, 'devices.add_testdefinition') && canViewParents;
  const canChange = hasPermission(user, 'devices.change_testdefinition');
  const canDelete = hasPermission(user, 'devices.delete_testdefinition');
  const canViewSections = hasPermission(user, 'algorithms.view_testsection');
  const canViewSignals = hasPermission(user, 'devices.view_signaldefinition');

  useEffect(() => {
    if (!canViewParents) return;
    const controller = new AbortController();
    listAll<DeviceType>('/device-types/', {}, controller.signal).then(setDevices).catch(() => {
      if (!controller.signal.aborted) setDeviceError('Could not load device types.');
    });
    return () => controller.abort();
  }, [canViewParents]);

  const selectedDevice = devices.find((item) => item.id === device);

  const remove = async (record: TestDefinition) => {
    try {
      await testDefinitions.remove(record.id);
      message.success('Test definition deleted.');
      reloadAfterListDelete(actionRef.current);
    } catch (error) {
      message.error(error instanceof Error ? error.message : 'Delete failed.');
    }
  };

  const columns: ProColumns<TestDefinition>[] = [
    { title: 'Test name', dataIndex: 'name', ellipsis: true },
    { title: 'Device type', dataIndex: 'device_type_name', hideInTable: Boolean(selectedDevice) },
    { title: 'Sample rate (Hz)', dataIndex: 'sample_rate_hz', align: 'right', width: 150 },
    {
      title: 'Actions', valueType: 'option', width: 200,
      hideInTable: !canChange && !canDelete && !canViewSections && !canViewSignals,
      render: (_, record) => (
        <Space>
          {canViewSections && <Button type="link" size="small" onClick={() => setSectionTest(record)}>Sections</Button>}
          {canViewSignals && <Link to={{
            pathname: '/signal-definitions',
            search: new URLSearchParams({ device_type: record.device_type, test: record.id }).toString(),
          }}>Signals</Link>}
          {(canChange || canDelete) && <Dropdown trigger={['click']} menu={{
            items: [
              ...(canChange ? [{ key: 'edit', label: 'Edit' }] : []),
              ...(canDelete ? [{ key: 'delete', label: 'Delete', danger: true }] : []),
            ],
            onClick: ({ key }) => {
              if (key === 'edit') {
                setEditing(record);
                setOpen(true);
              } else if (key === 'delete') {
                modal.confirm({
                  title: 'Delete test definition?', content: record.name,
                  onOk: () => remove(record), okText: 'Delete', okButtonProps: { danger: true },
                });
              }
            },
          }}>
            <Button aria-label={`More actions for ${record.name}`} type="text" size="small" icon={<MoreOutlined />} />
          </Dropdown>}
        </Space>
      ),
    },
  ];

  return (
    <PageContainer title="Test definitions" subTitle="Define tests and their sampling rates for each device type.">
      {[deviceError, loadError].filter(Boolean).map((error) => (
        <Alert key={error} type="error" showIcon title={error} style={{ marginBottom: 16 }} />
      ))}
      <ProTable<TestDefinition>
        actionRef={actionRef} columns={columns} rowKey="id"
        {...listTableDefaults}
        params={{ device_type: device, name: name.trim() || undefined }}
        headerTitle={<ListFilters>
          <FilterSearch label="Search test name" value={name} onChange={setName} />
          {canViewParents && <FilterSelect aria-label="Device type" placeholder="All device types" value={device}
            options={devices.map((item) => ({ value: item.id, label: item.name }))}
            onChange={setDevice} />}
        </ListFilters>}
        pagination={listPagination}
        scroll={{ x: selectedDevice ? 500 : 640 }}
        request={async (params) => {
          setLoadError(undefined);
          const result = await testDefinitions.list({
            page: params.current, page_size: params.pageSize, name: params.name, device_type: params.device_type,
          });
          return { data: result.results, success: true, total: result.count };
        }}
        onRequestError={(error) => setLoadError(error.message)}
        toolBarRender={() => canAdd ? [
          <Button key="create" type="primary" icon={<PlusOutlined />} onClick={() => {
            setEditing(undefined); setOpen(true);
          }}>New test</Button>,
        ] : []}
      />
      {open && <ModalForm<TestDefinitionInput>
        title={editing ? 'Edit test definition' : 'New test definition'}
        open={open} onOpenChange={setOpen} initialValues={editing ?? { device_type: device }}
        modalProps={{ destroyOnHidden: true }}
        submitter={{ searchConfig: { submitText: 'Save', resetText: 'Cancel' } }}
        onFinish={async (values) => {
          try {
            if (editing) await testDefinitions.update(editing.id, values);
            else await testDefinitions.create(values);
            message.success('Test definition saved.');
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
        <ProFormSelect name="device_type" label="Device type" debounceTime={300}
          rules={[{ required: true, message: 'Select a device type.' }]}
          fieldProps={{ 'aria-label': 'Device type', showSearch: true, filterOption: false, disabled: !canViewParents }}
          request={({ keyWords }) => {
            const selected = editing ? { value: editing.device_type, label: editing.device_type_name }
              : selectedDevice ? { value: selectedDevice.id, label: selectedDevice.name } : undefined;
            return canViewParents ? deviceOptions(keyWords, selected)
              : Promise.resolve(selected ? [selected] : []);
          }}
        />
        <ProFormDigit name="sample_rate_hz" label="Sample rate (Hz)" fieldProps={{ 'aria-label': 'Sample rate (Hz)' }}
          rules={[
            { required: true, message: 'Enter a sample rate.' },
            { validator: (_: unknown, value: number | null | undefined) => value == null || (Number.isFinite(value) && value > 0)
              ? Promise.resolve() : Promise.reject(new Error('Enter a number greater than zero.')) },
          ]}
        />
      </ModalForm>}
      {sectionTest && <SectionsDrawer key={sectionTest.id} test={sectionTest} user={user} onClose={() => setSectionTest(undefined)} />}
    </PageContainer>
  );
}
