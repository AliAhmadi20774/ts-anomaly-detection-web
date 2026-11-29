import { KeyOutlined, LogoutOutlined } from '@ant-design/icons';
import { ModalForm, ProFormText } from '@ant-design/pro-components';
import { useQueryClient } from '@tanstack/react-query';
import { history, useModel } from '@umijs/max';
import { App, Dropdown } from 'antd';
import { type ReactNode, useState } from 'react';
import { changePassword, signOut } from '@/services/auth';

interface PasswordFormValues {
  current_password: string;
  new_password: string;
  confirm_password: string;
}

export function AvatarDropdown({ children }: { children?: ReactNode }) {
  const { initialState, setInitialState } = useModel('@@initialState');
  const { message } = App.useApp();
  const queryClient = useQueryClient();
  const [passwordModalOpen, setPasswordModalOpen] = useState(false);

  const logout = async () => {
    try {
      await signOut();
      queryClient.clear();
      await setInitialState((state) => ({ ...state, currentUser: undefined }));
      history.replace('/user/login');
    } catch (error) {
      message.error(error instanceof Error ? error.message : 'Sign out failed.');
    }
  };

  return (
    <>
      <Dropdown
        placement="bottomRight"
        trigger={['click']}
        menu={{
          items: [
            ...(initialState?.currentUser
              ? [{
                  key: 'identity',
                  disabled: true,
                  label: `${initialState.currentUser.name} (${initialState.currentUser.username})`,
                },
                { type: 'divider' as const }]
              : []),
            { key: 'password', icon: <KeyOutlined />, label: 'Change password' },
            { key: 'logout', icon: <LogoutOutlined />, label: 'Sign out' },
          ],
          onClick: ({ key }) => {
            if (key === 'password') setPasswordModalOpen(true);
            else if (key === 'logout') void logout();
          },
        }}
      >
        <button
          type="button"
          aria-label="Account menu"
          style={{ background: 'none', border: 0, cursor: 'pointer', padding: 0 }}
        >
          {children}
        </button>
      </Dropdown>
      {passwordModalOpen && (
        <ModalForm<PasswordFormValues>
          title="Change password"
          open={passwordModalOpen}
          onOpenChange={setPasswordModalOpen}
          width={420}
          modalProps={{ destroyOnHidden: true }}
          submitter={{ searchConfig: { submitText: 'Save', resetText: 'Cancel' } }}
          onFinish={async (values) => {
            try {
              await changePassword({
                current_password: values.current_password,
                new_password: values.new_password,
              });
              message.success('Password updated.');
              return true;
            } catch (error) {
              message.error(error instanceof Error ? error.message : 'Password change failed.');
              return false;
            }
          }}
        >
          <ProFormText.Password
            name="current_password"
            label="Current password"
            fieldProps={{ 'aria-label': 'Current password', autoComplete: 'current-password' }}
            rules={[{ required: true, message: 'Enter your current password.' }]}
          />
          <ProFormText.Password
            name="new_password"
            label="New password"
            fieldProps={{ 'aria-label': 'New password', autoComplete: 'new-password' }}
            rules={[{ required: true, message: 'Enter a new password.' }]}
          />
          <ProFormText.Password
            name="confirm_password"
            label="Confirm new password"
            dependencies={['new_password']}
            fieldProps={{ 'aria-label': 'Confirm new password', autoComplete: 'new-password' }}
            rules={[
              { required: true, message: 'Confirm your new password.' },
              ({ getFieldValue }) => ({
                validator(_, value) {
                  if (!value || getFieldValue('new_password') === value) return Promise.resolve();
                  return Promise.reject(new Error('Passwords do not match.'));
                },
              }),
            ]}
          />
        </ModalForm>
      )}
    </>
  );
}
