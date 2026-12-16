import { type CurrentUser, hasPermission } from '@/services/auth';

export default function access(initialState: { currentUser?: CurrentUser } | undefined) {
  const user = initialState?.currentUser;
  return {
    canAdmin: Boolean(user?.is_superuser),
    canViewDeviceTypes: hasPermission(user, 'devices.view_devicetype'),
    canViewTestDefinitions: hasPermission(user, 'devices.view_testdefinition'),
    canViewSignalDefinitions: hasPermission(user, 'devices.view_signaldefinition'),
    canViewModels: hasPermission(user, 'algorithms.view_modelversion'),
    canViewSerialBatches: hasPermission(user, 'devices.view_measurementbatch'),
    canViewAnalysisJobs: hasPermission(user, 'devices.view_measurementbatch') && hasPermission(user, 'algorithms.view_analysisjob'),
    canViewUsers: Boolean(user?.is_superuser),
    canPreviewDat: ['devices.add_testrun', 'devices.view_devicetype', 'devices.view_testdefinition', 'devices.view_signaldefinition']
      .every((permission) => hasPermission(user, permission)),
  };
}

const landingPages = [
  ['canViewSerialBatches', '/serial-batches'],
  ['canPreviewDat', '/dat-preview'],
  ['canViewDeviceTypes', '/device-types'],
  ['canViewTestDefinitions', '/test-definitions'],
  ['canViewSignalDefinitions', '/signal-definitions'],
  ['canViewModels', '/models'],
  ['canViewUsers', '/users'],
] as const;

export function getLandingPath(user: CurrentUser): string | undefined {
  const permissions = access({ currentUser: user });
  return landingPages.find(([permission]) => permissions[permission])?.[1];
}
