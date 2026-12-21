import { describe, expect, it } from 'vitest';
import access, { getLandingPath } from './access';
import type { CurrentUser } from './services/auth';

const user: CurrentUser = {
  id: 2, username: '002', name: '002', is_superuser: false,
  permissions: ['devices.view_testdefinition'],
};

describe('Django permissions', () => {
  it('shows only the definition pages allowed by backend permissions', () => {
    expect(access({ currentUser: user })).toEqual({
      canAdmin: false, canViewDeviceTypes: false,
      canViewTestDefinitions: true, canViewSignalDefinitions: false,
      canViewSerialBatches: false,
      canViewAnalysisJobs: false,
      canViewModels: false,
      canViewUsers: false,
      canPreviewDat: false,
    });
  });

  it('allows a superuser to access every definition page', () => {
    expect(Object.values(access({
      currentUser: { ...user, is_superuser: true, permissions: [] },
    })).every(Boolean)).toBe(true);
  });

  it('does not grant access without an authenticated user', () => {
    expect(Object.values(access(undefined)).some(Boolean)).toBe(false);
  });

  it('grants batch access independently of definition access', () => {
    const permissions = access({ currentUser: {
      ...user, permissions: ['devices.view_measurementbatch'],
    } });
    expect(permissions.canViewSerialBatches).toBe(true);
    expect(permissions.canViewTestDefinitions).toBe(false);
  });

  it('grants model catalog access independently of definition access', () => {
    const permissions = access({ currentUser: {
      ...user, permissions: ['algorithms.view_modelversion'],
    } });
    expect(permissions.canViewModels).toBe(true);
    expect(permissions.canViewTestDefinitions).toBe(false);
  });
});

describe('Default landing page', () => {
  it('prefers Serial batches when several pages are available', () => {
    expect(getLandingPath({ ...user, permissions: [...user.permissions, 'devices.view_measurementbatch'] }))
      .toBe('/serial-batches');
  });

  it('chooses an allowed page when Serial batches is unavailable', () => {
    expect(getLandingPath(user)).toBe('/test-definitions');
  });

  it('does not send users without permissions to protected pages', () => {
    expect(getLandingPath({ ...user, permissions: [] })).toBeUndefined();
  });
});
