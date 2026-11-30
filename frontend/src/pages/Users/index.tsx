import { PlusOutlined } from '@ant-design/icons';
import type { ActionType, ProColumns, ProFormInstance } from '@ant-design/pro-components';
import { PageContainer, ProTable } from '@ant-design/pro-components';
import { useModel } from '@umijs/max';
import { Alert, App, Button, Popconfirm, Space, Tag } from 'antd';
import { useRef, useState } from 'react';
import { type UserRecord, users } from '@/services/users';
import { formatTehranDateTime } from '@/utils/dateTime';
import ResetPasswordModal from './ResetPasswordModal';
import UserFormModal from './UserFormModal';

function parseBooleanFilter(value: unknown): boolean | undefined {
  if (value === 'true' || value === true) return true;
  if (value === 'false' || value === false) return false;
  return undefined;
}

export default function UsersPage() {
  const { initialState } = useModel('@@initialState');
  const { message } = App.useApp();
  const actionRef = useRef<ActionType | undefined>(undefined);
  const formRef = useRef<ProFormInstance | undefined>(undefined);
  const [editing, setEditing] = useState<UserRecord>();
  const [formOpen, setFormOpen] = useState(false);
  const [resetTarget, setResetTarget] = useState<UserRecord>();
  const [loadError, setLoadError] = useState<string>();

  const currentUser = initialState?.currentUser;
  const isSuperuser = Boolean(currentUser?.is_superuser);

  const toggleActive = async (record: UserRecord) => {
    try {
      await users.update(record.id, { is_active: !record.is_active });
      message.success(record.is_active ? 'User deactivated.' : 'User activated.');
      void actionRef.current?.reload();
    } catch (error) {
      message.error(error instanceof Error ? error.message : 'Status update failed.');
    }
  };

  const remove = async (record: UserRecord) => {
    try {
      await users.remove(record.id);
      message.success('User deleted.');
      void actionRef.current?.reload();
    } catch (error) {
      message.error(error instanceof Error ? error.message : 'Delete failed.');
    }
  };

  const columns: ProColumns<UserRecord>[] = [
    {
      title: 'Personnel code',
      dataIndex: 'username',
      width: 160,
      render: (_, record) => (
        <Space size={6}>
          <span>{record.username}</span>
          {currentUser?.id === record.id && <Tag color="blue">You</Tag>}
        </Space>
      ),
    },
    {
      title: 'Full name',
      dataIndex: 'name',
      width: 200,
      search: false,
      ellipsis: true,
      render: (_, record) =>
        record.first_name || record.last_name ? `${record.first_name} ${record.last_name}`.trim() : '—',
    },
    {
      title: 'Role',
      key: 'role',
      search: false,
      width: 160,
      render: (_, record) =>
        record.is_superuser && record.is_staff ? (
          <Tag color="purple">System Admin</Tag>
        ) : (
          <Tag>Standard</Tag>
        ),
    },
    {
      title: 'Status',
      dataIndex: 'is_active',
      width: 110,
      valueType: 'select',
      valueEnum: {
        true: { text: 'Active', status: 'Success' },
        false: { text: 'Inactive', status: 'Default' },
      },
      render: (_, record) => (
        <Tag color={record.is_active ? 'green' : 'default'}>
          {record.is_active ? 'Active' : 'Inactive'}
        </Tag>
      ),
    },
    {
      title: 'Last login',
      dataIndex: 'last_login',
      search: false,
      width: 170,
      render: (_, record) => (record.last_login ? formatTehranDateTime(record.last_login) : 'Never'),
    },
    {
      title: 'Joined',
      dataIndex: 'date_joined',
      search: false,
      width: 170,
      render: (_, record) => formatTehranDateTime(record.date_joined),
    },
    {
      title: 'Actions',
      valueType: 'option',
      width: 260,
      hideInTable: !isSuperuser,
      render: (_, record) => {
        const isSelf = currentUser?.id === record.id;
        return (
          <Space size="small" wrap>
            <Button
              type="link"
              size="small"
              onClick={() => { setEditing(record); setFormOpen(true); }}
            >
              Edit
            </Button>
            <Button
              type="link"
              size="small"
              onClick={() => setResetTarget(record)}
            >
              Password
            </Button>
            {!isSelf && (
              <Popconfirm
                title={record.is_active ? `Deactivate ${record.username}?` : `Activate ${record.username}?`}
                onConfirm={() => toggleActive(record)}
                okText={record.is_active ? 'Deactivate' : 'Activate'}
              >
                <Button type="link" size="small">
                  {record.is_active ? 'Deactivate' : 'Activate'}
                </Button>
              </Popconfirm>
            )}
            {!isSelf && (
              <Popconfirm
                title={`Delete user ${record.username}?`}
                description="Users with recorded measurements cannot be deleted."
                onConfirm={() => remove(record)}
                okText="Delete"
                okButtonProps={{ danger: true }}
              >
                <Button type="link" size="small" danger>Delete</Button>
              </Popconfirm>
            )}
          </Space>
        );
      },
    },
  ];

  return (
    <PageContainer
      title="Users"
      subTitle="Manage system administrator accounts with full UI and Django admin access."
    >
      {loadError && <Alert type="error" showIcon title={loadError} style={{ marginBottom: 16 }} />}
      <ProTable<UserRecord>
        actionRef={actionRef}
        formRef={formRef}
        columns={columns}
        rowKey="id"
        search={{ labelWidth: 'auto', defaultCollapsed: false, optionRender: false }}
        form={{ onValuesChange: () => formRef.current?.submit() }}
        debounceTime={300}
        options={{ density: false, fullScreen: false, setting: false }}
        pagination={{ defaultPageSize: 20, showSizeChanger: true, pageSizeOptions: [20, 50, 100] }}
        scroll={{ x: 'max-content' }}
        request={async (params) => {
          setLoadError(undefined);
          const result = await users.list({
            page: params.current,
            page_size: params.pageSize,
            search: params.username,
            is_active: parseBooleanFilter(params.is_active),
          });
          return { data: result.results, success: true, total: result.count };
        }}
        onRequestError={(error) => setLoadError(error.message)}
        toolBarRender={() => isSuperuser ? [
          <Button
            key="create"
            type="primary"
            icon={<PlusOutlined />}
            onClick={() => { setEditing(undefined); setFormOpen(true); }}
          >
            New user
          </Button>,
        ] : []}
      />
      {formOpen && (
        <UserFormModal
          open={formOpen}
          onOpenChange={setFormOpen}
          editing={editing}
          currentUser={currentUser}
          onSaved={() => void actionRef.current?.reload()}
        />
      )}
      <ResetPasswordModal
        user={resetTarget}
        onClose={() => setResetTarget(undefined)}
        onSaved={() => void actionRef.current?.reload()}
      />
    </PageContainer>
  );
}
