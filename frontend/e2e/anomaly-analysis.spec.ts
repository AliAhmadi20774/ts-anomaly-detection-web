import { expect, type Page, test } from '@playwright/test';

test.use({ actionTimeout: 15_000 });

async function mockAnalysisApi(page: Page, options: { fail?: boolean; permissions?: string[]; noHistory?: boolean; holdRun?: boolean } = {}) {
  const requests: string[] = [];
  const posts: unknown[] = [];
  let role = options.permissions;
  let finishRun = () => {};
  const pendingRun = new Promise<void>((resolve) => { finishRun = resolve; });
  const saved = {
    id: 'saved-analysis', test_run: 'first', config: 'config-one', config_name: 'Current analysis',
    section_name: 'Start section', status: 'succeeded', started_at: '2026-11-22T07:00:00Z',
    finished_at: '2026-11-22T07:00:01Z', threshold: 0.35, source_sample_rate_hz: 1000,
    window_count: 45, anomaly_count: 5, error_message: '',
    settings_snapshot: { model: { algorithm_key: 'lstm_ae', version: 1 }, inputs: [{ feature_name: 'current_a', signal_name: 'current_a' }] },
  };
  const history = options.noHistory ? [] : [saved];
  const paged = (results: unknown[], count = results.length) => ({ count, next: null, previous: null, results });
  await page.route('**/backend/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    requests.push(path + url.search);
    const respond = (json: unknown, status = 200) => route.fulfill({ status, json });
    if (path.endsWith('/auth/me/')) return respond({
      id: 1, username: 'tester', name: 'Tester', is_superuser: role === undefined,
      permissions: role ?? [],
    });
    if (path.endsWith('/measurement-batches/batch/')) return respond({
      id: 'batch', created_at: '2026-11-22T07:00:00Z', recorded_by_code: 'tester', devices: [{
        id: 'serial', serial_number: 'SN-001', device_type: 'device', device_type_name: 'Device',
        tests: ['first', 'second'].map((id) => ({ id, test: `${id}-definition`, test_name: id,
          executed_at: '2026-11-20T07:00:00Z', sample_rate_hz: 1000 })),
      }],
    });
    if (/\/test-runs\/(first|second)\/$/.test(path)) return respond({ flat_result_data: null });
    if (path.endsWith('/section-model-configs/')) return respond(paged(url.searchParams.get('test') === 'first-definition' ? [{
      id: 'config-one', name: 'Current analysis', section_name: 'Start section', algorithm_name: 'LSTM Autoencoder',
      model_version_number: 1, signal_names: ['current_a'],
    }, { id: 'config-two', name: 'Current analysis', section_name: 'End section', algorithm_name: 'LSTM Autoencoder',
      model_version_number: 1, signal_names: ['current_a'] }] : []));
    if (path.endsWith('/analysis-runs/')) {
      if (request.method() === 'POST') {
        posts.push(request.postDataJSON());
        if (options.holdRun) await pendingRun;
        const next = { ...saved, id: 'new-analysis', section_name: 'End section', config: 'config-two',
          status: options.fail ? 'failed' : 'succeeded', error_message: options.fail ? 'Analysis execution failed.' : '',
          window_count: options.fail ? 0 : 45, anomaly_count: options.fail ? 0 : 5 };
        history.unshift(next);
        return options.fail ? respond({ analysis_id: next.id, detail: 'Analysis could not be completed.' }, 400) : respond(next, 201);
      }
      return respond(paged(url.searchParams.get('test_run') === 'first' ? history : []));
    }
    const found = history.find((item) => path.includes(`/analysis-runs/${item.id}/`));
    if (found && path.endsWith('/windows/')) {
      const status = url.searchParams.get('status');
      const all = Array.from({ length: 45 }, (_, index) => ({
        id: index + 1, start_sample: index * 25, end_sample: index * 25 + 50,
        start_time_s: index * 0.025, end_time_s: index * 0.025 + 0.05,
        score: index < 5 ? 0.5 : 0.1, status: index < 5 ? 'anomaly' : 'normal',
      })).filter((item) => !status || item.status === status);
      const index = (Number(url.searchParams.get('page') || 1) - 1) * 20;
      return respond(paged(all.slice(index, index + 20), all.length));
    }
    if (found) return respond(found);
    return respond({}, 404);
  });
  return { requests, posts, finishRun, setPermissions: (permissions: string[]) => { role = permissions; } };
}

test('executes a chosen section once and reads filtered, paginated history', async ({ page }) => {
  const api = await mockAnalysisApi(page, { holdRun: true });
  await page.goto('/serial-batches/batch/serials/serial');
  await expect(page.getByRole('button', { name: 'Anomaly detection', exact: true })).toBeVisible({ timeout: 30_000 });
  expect(api.requests.filter((url) => /analysis-runs|section-model-configs/.test(url))).toEqual([]);
  await page.getByRole('button', { name: 'Anomaly detection', exact: true }).click();
  const drawer = page.getByRole('dialog', { name: 'Anomaly detection · first' });
  await expect(drawer.getByRole('region', { name: 'Analysis results' })).toBeVisible();
  await expect(drawer.getByText('Start section · Current analysis', { exact: true })).toBeVisible();
  expect(api.requests.some((url) => url.includes('test=first-definition'))).toBe(true);
  expect(api.requests.some((url) => url.includes('test_run=first'))).toBe(true);
  expect(api.posts).toHaveLength(0);
  await drawer.getByRole('combobox', { name: 'Window filter' }).click();
  await drawer.getByRole('combobox', { name: 'Window filter' }).press('ArrowDown');
  await drawer.getByRole('combobox', { name: 'Window filter' }).press('Enter');
  await expect.poll(() => api.requests.some((url) => url.includes('status=anomaly'))).toBe(true);
  await expect(drawer.getByRole('row').filter({ hasText: 'Anomaly' })).toHaveCount(5);
  await drawer.getByRole('combobox', { name: 'Window filter' }).click();
  await drawer.getByRole('combobox', { name: 'Window filter' }).press('ArrowUp');
  await drawer.getByRole('combobox', { name: 'Window filter' }).press('Enter');
  await drawer.getByTitle('Next Page').click();
  await expect.poll(() => api.requests.some((url) => url.includes('/windows/?page=2'))).toBe(true);
  await drawer.getByRole('combobox', { name: 'Analysis configuration' }).click();
  await drawer.getByRole('combobox', { name: 'Analysis configuration' }).press('ArrowDown');
  await drawer.getByRole('combobox', { name: 'Analysis configuration' }).press('Enter');
  await drawer.getByRole('button', { name: 'Run analysis', exact: true }).click();
  await expect(drawer.getByRole('button', { name: 'Run analysis', exact: true })).toBeDisabled();
  await expect(drawer.getByRole('button', { name: 'Close', exact: true })).toHaveCount(0);
  await expect.poll(() => api.posts.length).toBe(1);
  api.finishRun();
  await expect(drawer.getByText('End section · Current analysis', { exact: true })).toBeVisible();
  expect(api.posts).toEqual([{ test_run: 'first', config: 'config-two' }]);
  await expect(drawer.getByRole('button', { name: 'Run analysis', exact: true })).toBeEnabled();
  await drawer.getByRole('button', { name: 'Refresh analysis history' }).click();
  await expect(drawer.getByText('End section · Current analysis', { exact: true })).toBeVisible();
  await expect(drawer.locator('.ant-spin-spinning')).toHaveCount(0);
  await expect(drawer.getByRole('cell', { name: '0.075', exact: true }).first()).toBeVisible();
  await expect(drawer.getByRole('cell', { name: '0.07500000000000001', exact: true })).toHaveCount(0);
  expect(api.posts).toHaveLength(1);
  await expect(drawer.getByText('config-two', { exact: true })).toHaveCount(0);
  await page.screenshot({ path: test.info().outputPath('analysis-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await expect(drawer.getByRole('button', { name: 'Run analysis', exact: true })).toBeVisible();
  await page.screenshot({ path: test.info().outputPath('analysis-mobile.png'), fullPage: true });
});

test('records failed attempts without retrying execution or fetching failed windows', async ({ page }) => {
  const api = await mockAnalysisApi(page, { fail: true, noHistory: true });
  await page.goto('/serial-batches/batch/serials/serial');
  await page.getByRole('button', { name: 'Anomaly detection', exact: true }).click();
  const drawer = page.getByRole('dialog', { name: 'Anomaly detection · first' });
  await expect(drawer.getByRole('button', { name: 'Run analysis', exact: true })).toBeEnabled();
  await drawer.getByRole('button', { name: 'Run analysis', exact: true }).click();
  await expect(drawer.getByRole('alert')).toContainText('Analysis execution failed.');
  expect(api.posts).toHaveLength(1);
  expect(api.requests.filter((url) => url.includes('/windows/'))).toHaveLength(0);
  await drawer.getByRole('button', { name: 'Refresh analysis history' }).click();
  await expect(drawer.getByRole('alert')).toContainText('Analysis execution failed.');
  expect(api.posts).toHaveLength(1);
});

test('switching tests clears the prior configuration and result selection', async ({ page }) => {
  const api = await mockAnalysisApi(page);
  await page.goto('/serial-batches/batch/serials/serial');
  await page.getByRole('button', { name: 'Anomaly detection', exact: true }).click();
  const first = page.getByRole('dialog', { name: 'Anomaly detection · first' });
  await expect(first.getByText('Start section · Current analysis', { exact: true })).toBeVisible();
  await first.getByRole('button', { name: 'Close', exact: true }).click();
  await page.getByRole('button', { name: 'second', exact: true }).click();
  await page.getByRole('button', { name: 'Anomaly detection', exact: true }).click();
  const second = page.getByRole('dialog', { name: 'Anomaly detection · second' });
  await expect(second.getByText('No analysis configuration for this test')).toBeVisible();
  await expect(second.getByText('Start section · Current analysis', { exact: true })).toHaveCount(0);
  await expect(second.getByRole('button', { name: 'Run analysis', exact: true })).toHaveCount(0);
  expect(api.requests.some((url) => url.includes('test=second-definition'))).toBe(true);
  expect(api.requests.some((url) => url.includes('test_run=second'))).toBe(true);
  expect(api.posts).toHaveLength(0);
});

test('read-only permissions allow history without execution or unauthorized window requests', async ({ page }) => {
  const base = ['devices.view_measurementbatch', 'devices.view_testrun'];
  const api = await mockAnalysisApi(page, { permissions: [...base, 'algorithms.view_analysisrun'] });
  await page.goto('/serial-batches/batch/serials/serial');
  await page.getByRole('button', { name: 'Anomaly detection', exact: true }).click();
  const drawer = page.getByRole('dialog', { name: 'Anomaly detection · first' });
  await expect(drawer.getByText('Start section · Current analysis', { exact: true })).toBeVisible();
  await expect(drawer.getByRole('button', { name: 'Run analysis', exact: true })).toHaveCount(0);
  expect(api.requests.filter((url) => /windows|section-model-configs/.test(url))).toHaveLength(0);
  api.setPermissions(base);
  await page.reload();
  await expect(page.getByRole('region', { name: 'Results for first', exact: true })).toBeVisible();
  await expect(page.getByRole('button', { name: 'Anomaly detection', exact: true })).toHaveCount(0);
  expect(api.posts).toHaveLength(0);
});
