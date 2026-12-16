import type { Settings as LayoutSettings } from '@ant-design/pro-components';
import type { RequestConfig, RunTimeLayoutConfig } from '@umijs/max';
import { history, Link } from '@umijs/max';
import type { ReactNode } from 'react';
import ErrorBoundary from '@/components/ErrorBoundary';
import OfflineBanner from '@/components/OfflineBanner';
import { AvatarDropdown } from '@/components/RightContent/AvatarDropdown';
import { type CurrentUser, getCurrentUser } from '@/services/auth';
import defaultSettings from '../config/defaultSettings';
import { errorConfig } from './requestErrorConfig';

const loginPath = '/user/login';
const sidebarGroups = [
  { key: 'workflow', name: 'Workflow', paths: ['/dat-preview', '/serial-batches'] },
  { key: 'configuration', name: 'Configuration', paths: ['/device-types', '/test-definitions', '/signal-definitions', '/models'] },
  { key: 'administration', name: 'Administration', paths: ['/users'] },
];

export async function getInitialState(): Promise<{
  settings?: Partial<LayoutSettings>;
  currentUser?: CurrentUser;
  fetchUserInfo?: () => Promise<CurrentUser | undefined>;
}> {
  const fetchUserInfo = async () => {
    try {
      return await getCurrentUser();
    } catch {
      return undefined;
    }
  };

  return {
    settings: defaultSettings,
    fetchUserInfo,
    currentUser: await fetchUserInfo(),
  };
}

export const layout: RunTimeLayoutConfig = ({ initialState }) => ({
  ...initialState?.settings,
  menu: { locale: true, ...initialState?.settings?.menu, type: 'group' },
  postMenuData: (items = []) => {
    const groupedPaths = new Set(sidebarGroups.flatMap(({ paths }) => paths));
    const itemsByPath = new Map(items.map((item) => [item.path, item]));
    const groups = sidebarGroups.flatMap(({ key, name, paths }) => {
      const children = paths.map((path) => itemsByPath.get(path)).filter((item) => item !== undefined);
      return children.length ? [{ key, name, children }] : [];
    });
    return [...groups, ...items.filter(({ path }) => !path || !groupedPaths.has(path))];
  },
  menuItemRender: (item, dom) =>
    item.path ? <Link to={item.path}>{dom}</Link> : dom,
  actionsRender: false,
  avatarProps: {
    title: initialState?.currentUser?.name,
    render: (_, children) => <AvatarDropdown>{children}</AvatarDropdown>,
  },
  footerRender: false,
  links: [],
  ErrorBoundary,
  onPageChange: () => {
    const { pathname, search, hash } = history.location;
    if (!initialState?.currentUser && pathname !== loginPath) {
      history.replace(`${loginPath}?redirect=${encodeURIComponent(pathname + search + hash)}`);
    }
  },
});

export const request: RequestConfig = { baseURL: '', ...errorConfig };

export function rootContainer(container: ReactNode) {
  return <><OfflineBanner /><ErrorBoundary>{container}</ErrorBoundary></>;
}
