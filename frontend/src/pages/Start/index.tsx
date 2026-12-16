import { Navigate, useModel } from '@umijs/max';
import { Result } from 'antd';
import { getLandingPath } from '@/access';

export default function StartPage() {
  const { initialState } = useModel('@@initialState');
  const user = initialState?.currentUser;
  if (!user) return <Navigate to="/user/login" replace />;

  const pathname = getLandingPath(user);
  return pathname
    ? <Navigate to={pathname} replace />
    : <Result status="403" title="No pages available" subTitle="Ask an administrator to grant access." />;
}
