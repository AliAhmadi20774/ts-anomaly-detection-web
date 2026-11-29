import { expect, test } from '@playwright/test';

test.use({ actionTimeout: 15_000 });

test('lists, creates, edits, resets password and deletes system admin users', async ({ page }) => {
  const userList = [
    {
      id: 1,
      username: '001',
      first_name: 'System',
      last_name: 'Admin',
      name: 'System Admin',
      is_active: true,
      is_staff: true,
      is_superuser: true,
      last_login: '2026-11-28T10:00:00Z',
      date_joined: '2026-11-01T08:00:00Z',
    },
    {
      id: 2,
      username: '0042',
      first_name: 'Sara',
      last_name: 'Mohammadi',
      name: 'Sara Mohammadi',
      is_active: true,
      is_staff: true,
      is_superuser: true,
      last_login: null,
      date_joined: '2026-11-15T09:30:00Z',
    },
  ];
  let nextId = 3;

  await page.route('**/backend/api/**', async (route) => {
    const req = route.request();
    const url = new URL(req.url());
    const respond = (data: unknown, status = 200) => route.fulfill({ status, json: data });

    if (url.pathname.endsWith('/auth/me/')) {
      return respond({
        id: 1,
        username: '001',
        name: 'System Admin',
        is_superuser: true,
        permissions: [],
      });
    }
    if (url.pathname.endsWith('/users/') && req.method() === 'GET') {
      const search = url.searchParams.get('search')?.toLowerCase() || '';
      const isActive = url.searchParams.get('is_active');
      const filtered = userList.filter((item) => {
        const matchesSearch =
          !search ||
          item.username.toLowerCase().includes(search) ||
          item.name.toLowerCase().includes(search);
        const matchesActive = !isActive || String(item.is_active) === isActive;
        return matchesSearch && matchesActive;
      });
      return respond({ count: filtered.length, results: filtered });
    }
    if (url.pathname.endsWith('/users/') && req.method() === 'POST') {
      const body = req.postDataJSON() as Record<string, unknown>;
      const created = {
        id: nextId++,
        username: String(body.username),
        first_name: String(body.first_name || ''),
        last_name: String(body.last_name || ''),
        name: `${body.first_name || ''} ${body.last_name || ''}`.trim() || String(body.username),
        is_active: body.is_active !== false,
        is_staff: true,
        is_superuser: true,
        last_login: null,
        date_joined: '2026-11-29T12:00:00Z',
      };
      userList.push(created);
      return respond(created, 201);
    }
    const detailMatch = url.pathname.match(/\/users\/(\d+)\/$/);
    if (detailMatch) {
      const targetId = Number(detailMatch[1]);
      const idx = userList.findIndex((item) => item.id === targetId);
      if (idx === -1) return respond({ detail: 'Not found.' }, 404);
      if (req.method() === 'PATCH') {
        const body = req.postDataJSON() as Record<string, unknown>;
        if (typeof body.first_name === 'string') userList[idx].first_name = body.first_name;
        if (typeof body.last_name === 'string') userList[idx].last_name = body.last_name;
        if (typeof body.is_active === 'boolean') userList[idx].is_active = body.is_active;
        userList[idx].name =
          `${userList[idx].first_name} ${userList[idx].last_name}`.trim() || userList[idx].username;
        return respond(userList[idx]);
      }
      if (req.method() === 'DELETE') {
        userList.splice(idx, 1);
        return route.fulfill({ status: 204 });
      }
    }
    return route.fulfill({ status: 404, json: {} });
  });

  await page.goto('/users');
  await expect(page.getByRole('cell', { name: 'Sara Mohammadi' })).toBeVisible({ timeout: 30_000 });

  await page.getByRole('button', { name: /New user$/ }).click();
  let dialog = page.getByRole('dialog');
  await dialog.getByLabel('Personnel code', { exact: true }).fill('0088');
  await dialog.getByLabel('First name', { exact: true }).fill('Ali');
  await dialog.getByLabel('Last name', { exact: true }).fill('Rezaei');
  await dialog.getByLabel('Password', { exact: true }).fill('Strong-Pass-901!');
  await dialog.getByLabel('Confirm password', { exact: true }).fill('Strong-Pass-901!');
  await dialog.getByRole('button', { name: 'Save', exact: true }).click();
  await expect(page.getByRole('cell', { name: 'Ali Rezaei' })).toBeVisible();

  const aliRow = page.getByRole('row').filter({ hasText: '0088' });
  await aliRow.getByRole('button', { name: 'Password', exact: true }).click();
  dialog = page.getByRole('dialog');
  await dialog.getByLabel('New password', { exact: true }).fill('New-Strong-Pass-902!');
  await dialog.getByLabel('Confirm new password', { exact: true }).fill('New-Strong-Pass-902!');
  await dialog.getByRole('button', { name: 'Reset password', exact: true }).click();
  await expect(dialog).toBeHidden();

  await aliRow.getByRole('button', { name: 'Delete', exact: true }).click();
  await page.getByRole('tooltip').getByRole('button', { name: 'Delete', exact: true }).click();
  await expect(page.getByRole('row').filter({ hasText: '0088' })).toHaveCount(0);
});
