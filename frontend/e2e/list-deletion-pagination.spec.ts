import { expect, test } from '@playwright/test';

const cases = [
  { path: 'device-types', menu: false },
  { path: 'test-definitions', menu: true },
  { path: 'signal-definitions', menu: true },
  { path: 'users', menu: false },
];

for (const { path, menu } of cases) {
  test(`${path} stays on a nonempty page and returns to the previous page when emptied`, async ({ page }) => {
    const requestsAfterDelete: number[] = [];
    const rows = Array.from({ length: 42 }, (_, index) => {
      const label = `Entry ${String(index + 1).padStart(2, '0')}`;
      return { id: index + 10, name: label, username: label, device_type: 'device', device_type_name: 'Motor',
        test: 'test', test_name: 'Vibration', sample_rate_hz: 1000, first_name: '', last_name: '', is_active: true,
        is_staff: true, is_superuser: true, last_login: null, date_joined: '2026-01-01T00:00:00Z' };
    });
    const deleted: number[] = [];
    await page.route('**/backend/api/**', async (route) => {
      const url = new URL(route.request().url());
      const api = `/backend/api/${path}/`;
      const respond = (json: unknown, status = 200) => route.fulfill({ json, status });
      if (url.pathname.endsWith('/auth/me/')) return respond({ id: 1, username: 'admin', is_superuser: true, permissions: [] });
      if (route.request().method() === 'DELETE' && url.pathname.startsWith(api)) {
        deleted.push(Number(url.pathname.slice(api.length).split('/')[0]));
        return route.fulfill({ status: 204 });
      }
      if (url.pathname === api) {
        const pageNumber = Number(url.searchParams.get('page') ?? 1);
        const pageSize = Number(url.searchParams.get('page_size') ?? 20);
        const remaining = rows.filter(({ id }) => !deleted.includes(id));
        if (deleted.length) requestsAfterDelete.push(pageNumber);
        const start = (pageNumber - 1) * pageSize;
        if (pageNumber > 1 && start >= remaining.length) return respond({ detail: 'Invalid page.' }, 404);
        return respond({ count: remaining.length, next: null, previous: null, results: remaining.slice(start, start + pageSize) });
      }
      if (url.pathname.endsWith('/device-types/') || url.pathname.endsWith('/test-definitions/')) {
        return respond({ count: 0, next: null, previous: null, results: [] });
      }
      return respond({}, 404);
    });

    const remove = async (label: string) => {
      const row = page.getByRole('row').filter({ hasText: label });
      if (menu) {
        await row.getByRole('button', { name: `More actions for ${label}` }).click();
        await page.getByRole('menuitem', { name: 'Delete', exact: true }).click();
        await page.getByRole('dialog').getByRole('button', { name: 'Delete', exact: true }).click();
      } else {
        await row.getByRole('button', { name: 'Delete', exact: true }).click();
        await page.locator('.ant-popconfirm:visible').getByRole('button', { name: 'Delete', exact: true }).click();
      }
    };

    await page.goto(`/${path}`);
    await expect(page.getByRole('cell', { name: 'Entry 01', exact: true })).toBeVisible({ timeout: 30_000 });
    await page.getByTitle('3', { exact: true }).click();
    await expect(page.getByRole('cell', { name: 'Entry 41', exact: true })).toBeVisible();
    await remove('Entry 41');
    await expect(page.getByRole('cell', { name: 'Entry 41', exact: true })).toHaveCount(0);
    await expect(page.getByRole('cell', { name: 'Entry 42', exact: true })).toBeVisible();
    expect(requestsAfterDelete).toEqual([3]);
    requestsAfterDelete.length = 0;

    await remove('Entry 42');
    await expect(page.getByRole('cell', { name: 'Entry 21', exact: true })).toBeVisible();
    await expect(page.getByText('Invalid page.', { exact: true })).toHaveCount(0);
    expect(requestsAfterDelete).toEqual([2]);
  });
}
