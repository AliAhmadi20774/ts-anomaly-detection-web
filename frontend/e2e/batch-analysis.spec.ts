import { expect, type Page, test } from '@playwright/test';

test.use({ actionTimeout: 15_000 });

async function mockBatchApi(page: Page, options: { saved?: boolean; conflict?: boolean; permissions?: string[] } = {}) {
  const requests: string[] = [];
  const posts: unknown[] = [];
  let roles = options.permissions;
  let exists = Boolean(options.saved);
  let complete = Boolean(options.saved);
  let release = () => {};
  const startGate = new Promise<void>((resolve) => { release = resolve; });
  const job = () => ({ id: 'job-one', batch: 'batch', test: null, test_name: '', status: complete ? 'completed' : 'running',
    created_at: '2026-11-22T07:00:00Z', total_count: 45, completed_count: complete ? 45 : 10, failed_count: 0, skipped_count: 2 });
  const paged = (results: unknown[], count = results.length) => ({ count, next: null, previous: null, results });
  await page.route('**/backend/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    requests.push(path + url.search);
    const respond = (json: unknown, status = 200) => route.fulfill({ status, json });
    if (path.endsWith('/auth/me/')) return respond({ id: 1, username: 'tester', name: 'Tester', is_superuser: roles === undefined, permissions: roles ?? [] });
    if (path.endsWith('/measurement-batches/batch/')) return respond({ id: 'batch', created_at: '2026-11-22T07:00:00Z', recorded_by_code: 'tester',
      devices: ['SN-001', 'SN-002'].map((serial_number, index) => ({ id: `serial-${index}`, device_type: 'device', device_type_name: 'Device', serial_number, tests: [{ id: 'run', test: 'test-one', test_name: 'Current test', sample_rate_hz: 1000, executed_at: '2026-11-20T07:00:00Z' }] })) });
    if (path.endsWith('/batch-analysis-runs/options/')) return respond({ tests: [{ id: 'test-one', name: 'Current test' }, { id: 'test-two', name: 'Other test' }] });
    if (path.endsWith('/batch-analysis-runs/')) {
      if (request.method() === 'POST') {
        posts.push(request.postDataJSON());
        await startGate;
        exists = true;
        return options.conflict ? respond({ detail: 'This batch already has an active analysis.', job_id: 'job-one' }, 409) : respond(job(), 202);
      }
      return respond(paged(exists ? [job()] : []));
    }
    if (path.endsWith('/batch-analysis-runs/job-one/items/')) {
      const rows = Array.from({ length: 45 }, (_, index) => ({
        id: `item-${index}`, device_run: `serial-${index % 2}`, serial_number: index % 2 ? 'SN-002' : 'SN-001',
        test_name: index >= 43 ? 'Other test' : 'Current test', section_name: index >= 43 ? '' : 'Start', config_name: 'Current',
        status: index === 43 ? 'missing_test' : index === 44 ? 'unconfigured' : !complete && index >= 10 ? 'pending' : 'succeeded',
        analysis_id: index < 43 && (complete || index < 10) ? `analysis-${index}` : null,
        threshold: index < 43 ? 0.35 : null, window_count: index < 43 ? 39 : 0, anomaly_count: index === 0 ? 3 : 0,
        decision: index >= 43 || (!complete && index >= 10) ? 'unassessed' : index === 0 ? 'anomaly' : 'normal', error_message: '',
      })).filter((item) => (!url.searchParams.get('decision') || item.decision === url.searchParams.get('decision'))
        && (!url.searchParams.get('search') || item.serial_number.includes(url.searchParams.get('search')!)));
      const offset = (Number(url.searchParams.get('page') || 1) - 1) * 20;
      return respond(paged(rows.slice(offset, offset + 20), rows.length));
    }
    if (path.endsWith('/batch-analysis-runs/job-one/')) return respond(job());
    if (/\/analysis-runs\/analysis-\d+\/windows\/$/.test(path)) return respond(paged([{ id: 1, start_time_s: 0, end_time_s: 0.05, score: 0.5, status: 'anomaly' }]));
    if (/\/analysis-runs\/analysis-\d+\/$/.test(path)) return respond({ id: 'analysis-0', config_name: 'Current', section_name: 'Start', status: 'succeeded',
      threshold: 0.35, window_count: 39, anomaly_count: 3, settings_snapshot: { model: { algorithm_key: 'lstm_ae', version: 1 }, inputs: [{ signal_name: 'current_a' }] } });
    return respond({}, 404);
  });
  return { requests, posts, release, finish: () => { complete = true; }, setRoles: (permissions: string[]) => { roles = permissions; } };
}

test('runs all tests once, polls progress, reopens history and reviews filtered results in the app', async ({ page }) => {
  const api = await mockBatchApi(page);
  await page.goto('/serial-batches/batch');
  await expect(page.getByRole('button', { name: 'Anomaly detection', exact: true })).toBeVisible({ timeout: 30_000 });
  expect(api.requests.filter((url) => url.includes('batch-analysis-runs'))).toEqual([]);
  await page.getByRole('button', { name: 'Anomaly detection', exact: true }).click();
  const drawer = page.getByRole('dialog', { name: 'Batch anomaly detection' });
  const run = drawer.getByRole('button', { name: 'Run batch analysis', exact: true });
  await expect(run).toBeEnabled();
  await run.click();
  await expect(run).toBeDisabled();
  await expect.poll(() => api.posts.length).toBe(1);
  api.release();
  await expect(drawer.getByText('10 / 45', { exact: true })).toBeVisible();
  await expect(run).toBeDisabled();
  expect(api.posts).toEqual([{ batch: 'batch', test: null }]);
  await expect.poll(() => api.requests.filter((url) => url.endsWith('/job-one/')).length).toBeGreaterThan(1);
  await drawer.getByRole('button', { name: 'Close', exact: true }).click();
  api.finish();
  await page.getByRole('button', { name: 'Anomaly detection', exact: true }).click();
  await expect(drawer.getByText('45 / 45', { exact: true })).toBeVisible();
  await expect(run).toBeEnabled();
  expect(api.posts).toHaveLength(1);
  await drawer.getByRole('combobox', { name: 'Batch result filter' }).click();
  await drawer.getByRole('combobox', { name: 'Batch result filter' }).press('ArrowDown');
  await drawer.getByRole('combobox', { name: 'Batch result filter' }).press('Enter');
  await expect.poll(() => api.requests.some((url) => url.includes('decision=anomaly'))).toBe(true);
  await expect(drawer.getByRole('row').filter({ hasText: 'SN-001' })).toHaveCount(1);
  await drawer.getByRole('button', { name: 'Expand row', exact: true }).click();
  await expect(drawer.getByRole('region', { name: 'Analysis results', exact: true })).toBeVisible();
  await expect(drawer.getByText('Start · Current', { exact: true })).toBeVisible();
  await drawer.getByRole('button', { name: 'Collapse row', exact: true }).click();
  await drawer.getByRole('combobox', { name: 'Batch result filter' }).click();
  await drawer.getByRole('combobox', { name: 'Batch result filter' }).press('ArrowUp');
  await drawer.getByRole('combobox', { name: 'Batch result filter' }).press('Enter');
  await drawer.getByTitle('Next Page').click();
  await expect.poll(() => api.requests.some((url) => url.includes('/items/?page=2'))).toBe(true);
  await drawer.getByRole('textbox', { name: 'Search analysis serials' }).fill('SN-002');
  await expect.poll(() => api.requests.some((url) => url.includes('search=SN-002'))).toBe(true);
  await expect(drawer.getByRole('row').filter({ hasText: 'SN-001' })).toHaveCount(0);
  await drawer.getByRole('textbox', { name: 'Search analysis serials' }).clear();
  await expect(drawer.locator('.ant-spin-spinning')).toHaveCount(0);
  await drawer.locator('.ant-drawer-body').evaluate((element) => { element.scrollTop = 0; });
  await page.screenshot({ path: test.info().outputPath('batch-analysis-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await expect.poll(async () => {
    const bounds = await drawer.boundingBox();
    return Boolean(bounds && bounds.x >= 0 && bounds.x + bounds.width <= 391);
  }).toBe(true);
  await drawer.locator('.ant-drawer-body').evaluate((element) => { element.scrollTop = 0; });
  await expect(run).toBeInViewport();
  await page.screenshot({ path: test.info().outputPath('batch-analysis-mobile.png'), fullPage: true });
});

test('sends a selected test and handles another user starting the same batch without retrying', async ({ page }) => {
  const api = await mockBatchApi(page, { conflict: true });
  await page.goto('/serial-batches/batch');
  await page.getByRole('button', { name: 'Anomaly detection', exact: true }).click();
  const drawer = page.getByRole('dialog', { name: 'Batch anomaly detection' });
  await expect(drawer.getByRole('button', { name: 'Run batch analysis', exact: true })).toBeEnabled();
  await drawer.getByRole('combobox', { name: 'Tests to analyze' }).click();
  await drawer.getByRole('combobox', { name: 'Tests to analyze' }).press('ArrowDown');
  await drawer.getByRole('combobox', { name: 'Tests to analyze' }).press('Enter');
  await drawer.getByRole('button', { name: 'Run batch analysis', exact: true }).click();
  api.release();
  await expect(drawer.getByRole('alert')).toContainText('already has an active analysis');
  await expect(drawer.getByText('10 / 45', { exact: true })).toBeVisible();
  expect(api.posts).toEqual([{ batch: 'batch', test: 'test-one' }]);
  await drawer.getByRole('button', { name: 'Refresh batch history' }).click();
  await expect(drawer.getByRole('button', { name: 'Run batch analysis', exact: true })).toBeDisabled();
  expect(api.posts).toHaveLength(1);
});

test('read-only permissions show saved results without execution controls or unauthorized details', async ({ page }) => {
  const base = ['devices.view_measurementbatch'];
  const api = await mockBatchApi(page, { saved: true, permissions: [...base, 'algorithms.view_batchanalysisrun', 'algorithms.view_batchanalysistask'] });
  await page.goto('/serial-batches/batch');
  await page.getByRole('button', { name: 'Anomaly detection', exact: true }).click();
  const drawer = page.getByRole('dialog', { name: 'Batch anomaly detection' });
  await expect(drawer.getByRole('row').filter({ hasText: 'SN-001' }).first()).toBeVisible();
  await expect(drawer.getByRole('button', { name: 'Run batch analysis', exact: true })).toHaveCount(0);
  await expect(drawer.getByRole('button', { name: 'Expand row', exact: true })).toHaveCount(0);
  expect(api.requests.some((url) => url.includes('/options/'))).toBe(false);
  expect(api.posts).toHaveLength(0);
  api.setRoles(base);
  await page.reload();
  await expect(page.getByRole('region', { name: 'Batch overview', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Anomaly detection', exact: true })).toHaveCount(0);
});
