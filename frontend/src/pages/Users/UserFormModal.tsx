import {
  ModalForm,
  ProFormSwitch,
  ProFormText,
} from '@ant-design/pro-components';
import { Alert, App, Space } from 'antd';
import type { CurrentUser } from '@/services/auth';
import { type UserRecord, users } from '@/services/users';

interface UserFormValues {
  username: string;
  first_name?: string;
  last_name?: string;
  password?: string;
  confirm_password?: string;
  is_active: boolean;
}

interface UserFormModalProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  editing?: UserRecord;
  currentUser?: CurrentUser;
  onSaved: () => void;
}

export default function UserFormModal({
  open,
  onOpenChange,
  editing,
  currentUser,
  onSaved,
}: UserFormModalProps) {
  const { message } = App.useApp();
  const isSelf = Boolean(editing && currentUser && editing.id === currentUser.id);

  const initialValues: Partial<UserFormValues> = editing
    ? {
        username: editing.username,
        first_name: editing.first_name,
        last_name: editing.last_name,
        is_active: editing.is_active,
      }
    : {
        is_active: true,
      };

  return (
    <ModalForm<UserFormValues>
      title={editing ? `Edit user: ${editing.username}` : 'New system admin'}
      open={open}
      onOpenChange={onOpenChange}
      width={500}
      initialValues={initialValues}
      modalProps={{ destroyOnHidden: true }}
      submitter={{ searchConfig: { submitText: 'Save', resetText: 'Cancel' } }}
      onFinish={async (values) => {
        try {
          const payload = {
            username: values.username,
            first_name: values.first_name ?? '',
            last_name: values.last_name ?? '',
            is_active: values.is_active,
          };
          if (editing) {
            await users.update(editing.id, payload);
          } else {
            await users.create({ ...payload, password: values.password || '' });
          }
          message.success(editing ? 'User updated.' : 'User created.');
          onSaved();
          return true;
        } catch (error) {
          message.error(error instanceof Error ? error.message : 'Save failed.');
          return false;
        }
      }}
    >
      <Alert
        type="info"
        showIcon
        title="Full system access"
        description="Users created here are Superusers with full access to the entire UI and Django admin."
        style={{ marginBottom: 16 }}
      />
      <ProFormText
        name="username"
        label="Personnel code"
        fieldProps={{ 'aria-label': 'Personnel code', autoComplete: 'off' }}
        rules={[
          { required: true, whitespace: true, message: 'Enter a personnel code.' },
        ]}
      />
      <Space size="middle" style={{ display: 'flex' }} styles={{ item: { flex: 1 } }}>
        <ProFormText
          name="first_name"
          label="First name"
          fieldProps={{ 'aria-label': 'First name' }}
        />
        <ProFormText
          name="last_name"
          label="Last name"
          fieldProps={{ 'aria-label': 'Last name' }}
        />
      </Space>

      {!editing && (
        <Space size="middle" style={{ display: 'flex' }} styles={{ item: { flex: 1 } }}>
          <ProFormText.Password
            name="password"
            label="Password"
            fieldProps={{ 'aria-label': 'Password', autoComplete: 'new-password' }}
            rules={[{ required: true, message: 'Enter a password.' }]}
          />
          <ProFormText.Password
            name="confirm_password"
            label="Confirm password"
            dependencies={['password']}
            fieldProps={{ 'aria-label': 'Confirm password', autoComplete: 'new-password' }}
            rules={[
              { required: true, message: 'Confirm the password.' },
              ({ getFieldValue }) => ({
                validator(_, value) {
                  if (!value || getFieldValue('password') === value) return Promise.resolve();
                  return Promise.reject(new Error('Passwords do not match.'));
                },
              }),
            ]}
          />
        </Space>
      )}

      <ProFormSwitch
        name="is_active"
        label="Active"
        fieldProps={{ disabled: isSelf }}
        tooltip={isSelf ? 'You cannot deactivate your own account.' : undefined}
      />
    </ModalForm>
  );
}
