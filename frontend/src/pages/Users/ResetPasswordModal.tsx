import { ModalForm, ProFormText } from '@ant-design/pro-components';
import { App } from 'antd';
import { type UserRecord, users } from '@/services/users';

interface ResetPasswordValues {
  password: string;
  confirm_password: string;
}

interface ResetPasswordModalProps {
  user?: UserRecord;
  onClose: () => void;
  onSaved: () => void;
}

export default function ResetPasswordModal({ user, onClose, onSaved }: ResetPasswordModalProps) {
  const { message } = App.useApp();

  if (!user) return null;

  return (
    <ModalForm<ResetPasswordValues>
      title={`Reset password: ${user.username}`}
      open={Boolean(user)}
      onOpenChange={(open) => { if (!open) onClose(); }}
      width={420}
      modalProps={{ destroyOnHidden: true }}
      submitter={{ searchConfig: { submitText: 'Reset password', resetText: 'Cancel' } }}
      onFinish={async (values) => {
        try {
          await users.update(user.id, { password: values.password });
          message.success(`Password updated for ${user.username}.`);
          onSaved();
          return true;
        } catch (error) {
          message.error(error instanceof Error ? error.message : 'Password reset failed.');
          return false;
        }
      }}
    >
      <ProFormText.Password
        name="password"
        label="New password"
        fieldProps={{ 'aria-label': 'New password', autoComplete: 'new-password' }}
        rules={[{ required: true, message: 'Enter a new password.' }]}
      />
      <ProFormText.Password
        name="confirm_password"
        label="Confirm new password"
        dependencies={['password']}
        fieldProps={{ 'aria-label': 'Confirm new password', autoComplete: 'new-password' }}
        rules={[
          { required: true, message: 'Confirm the new password.' },
          ({ getFieldValue }) => ({
            validator(_, value) {
              if (!value || getFieldValue('password') === value) return Promise.resolve();
              return Promise.reject(new Error('Passwords do not match.'));
            },
          }),
        ]}
      />
    </ModalForm>
  );
}
