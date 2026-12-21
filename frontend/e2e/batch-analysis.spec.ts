import { expect, type Page, test } from '@playwright/test';

test.use({ actionTimeout: 15_000 });

async function mockBatchApi(page: Page, options: {
  saved?: boolean; conflict?: boolean; permissions?: string[]; images?: boolean; imageCount?: number; paginateReview?: boolean;
  rankedReport?: boolean; running?: boolean;
} = {}) {
  const requests: string[] = [];
  const posts: unknown[] = [];
  let roles = options.permissions;
  let exists = Boolean(options.saved);
  let complete = Boolean(options.saved && !options.running);
  let completedCount = 10;
  const tests = [{ id: 'test-one', name: 'Current test' }, { id: 'test-two', name: 'Other test' }, { id: 'test-three', name: 'Third test' }];
  let selectedTests = tests.map((test) => test.id);
  let release = () => {};
  const startGate = new Promise<void>((resolve) => { release = resolve; });
  const job = () => ({ id: 'job-one', batch: 'batch',
    tests: tests.filter(({ id }) => selectedTests.includes(id)), status: complete ? 'completed' : 'running',
    generate_images: Boolean(options.images), generate_normal_images: false,
    created_at: '2026-11-22T07:00:00Z', total_count: 45, completed_count: complete ? 45 : completedCount, failed_count: 0, skipped_count: 2 });
  const paged = (results: unknown[], count = results.length) => ({ count, next: null, previous: null, results });
  const matchesDecision = (value: string, requested: string | null) =>
    requested === 'needs_review' ? value !== 'normal' : !requested || value === requested;
  await page.context().route('**/backend/api/**', async (route) => {
    const request = route.request();
    const url = new URL(request.url());
    const path = url.pathname;
    requests.push(path + url.search);
    const respond = (json: unknown, status = 200) => route.fulfill({ status, json });
    if (path.endsWith('/auth/me/')) return respond({ id: 1, username: 'tester', name: 'Tester', is_superuser: roles === undefined, permissions: roles ?? [] });
    if (path.endsWith('/test-runs/run/')) return respond({ flat_result_data: null });
    if (path.endsWith('/test-runs/run/signals/')) return respond([
      { id: 'signal', name: 'current_a', sample_count: 1001 }, { id: 'voltage', name: 'voltage_v', sample_count: 1001 },
      { id: 'unrelated', name: 'humidity_pct', sample_count: 1001 },
    ]);
    if (path.endsWith('/test-runs/run/signals/signal/')) return respond({ id: 'signal', name: 'current_a',
      samples: Array.from({ length: 1001 }, (_, index) => 1 + Math.sin(index / 20) * 0.5) });
    if (path.endsWith('/test-runs/run/signals/voltage/')) return respond({ id: 'voltage', name: 'voltage_v',
      samples: Array.from({ length: 1001 }, (_, index) => 12 + Math.cos(index / 30) * 0.25) });
    if (path.endsWith('/test-runs/run/signals/unrelated/')) return respond({ id: 'unrelated', name: 'humidity_pct', samples: Array(1001).fill(6) });
    if (path.endsWith('/test-runs/other-run/')) return respond({ id: 'other-run', sample_rate_hz: 500, flat_result_data: null });
    if (path.endsWith('/test-runs/other-run/signals/')) return respond([{ id: 'other-signal', name: 'pressure_bar', sample_count: 2 }]);
    if (path.endsWith('/test-runs/other-run/signals/other-signal/')) return respond({ id: 'other-signal', name: 'pressure_bar', samples: [2, 3] });
    if (path.endsWith('/measurement-batches/batch/')) return respond({ id: 'batch', created_at: '2026-11-22T07:00:00Z', recorded_by_code: 'tester',
      devices: ['SN-001', 'SN-002'].map((serial_number, index) => ({ id: `serial-${index}`, device_type: 'device', device_type_name: 'Device', serial_number, tests: [{ id: 'run', test: 'test-one', test_name: 'Current test', sample_rate_hz: 1000, executed_at: '2026-11-20T07:00:00Z' }] })) });
    if (path.endsWith('/analysis-jobs/options/')) return respond({ tests });
    if (path.endsWith('/analysis-jobs/')) {
      if (request.method() === 'POST') {
        const payload = request.postDataJSON();
        posts.push(payload);
        if (!options.conflict) selectedTests = payload.tests;
        await startGate;
        exists = true;
        return options.conflict ? respond({ detail: 'This batch already has an active analysis.', job_id: 'job-one' }, 409) : respond(job(), 202);
      }
      return respond(paged(exists ? [job()] : []));
    }
    if (path.endsWith('/analysis-jobs/job-one/items/')) {
      const rows = Array.from({ length: 45 }, (_, index) => ({
        id: `item-${index}`, device_run: `serial-${index % 2}`, serial_number: index % 2 ? 'SN-002' : 'SN-001',
        test_name: index >= 43 ? 'Other test' : 'Current test', section_name: index >= 43 ? '' : 'Start', config_name: 'Current',
        status: index === 43 ? 'missing_test' : index === 44 ? 'unconfigured' : !complete && index >= 10 ? 'pending'
          : options.paginateReview && index >= 22 ? 'failed' : 'succeeded',
        analysis_id: index < 43 && (complete || index < 10) ? `analysis-${index}` : null,
        threshold: index < 43 ? 0.35 : null, critical_threshold: index < 43 ? 0.45 : null, window_count: index < 43 ? 39 : 0, anomaly_count: index === 0 ? 3 : 0,
        decision: index >= (options.paginateReview ? 22 : 43) || (!complete && index >= 10)
          ? 'unassessed' : index === 0 ? 'anomaly' : 'normal', error_message: '',
      })).filter((item) => matchesDecision(item.decision, url.searchParams.get('decision'))
        && (!url.searchParams.get('search') || item.serial_number.includes(url.searchParams.get('search')!)));
      const offset = (Number(url.searchParams.get('page') || 1) - 1) * 20;
      return respond(paged(rows.slice(offset, offset + 20), rows.length));
    }
    if (path.endsWith('/analysis-jobs/job-one/')) return respond(job());
    if (path.endsWith('/analysis-jobs/job-one/pdf/')) return route.fulfill({ contentType: 'application/pdf',
      headers: { 'Content-Disposition': 'attachment; filename="anomaly-report.pdf"', 'Cache-Control': 'no-store' },
      body: '%PDF-1.7\n%%EOF' });
    if (path.endsWith('/analysis-jobs/job-one/image/')) return route.fulfill({ contentType: 'image/png',
      body: Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+aN1cAAAAASUVORK5CYII=', 'base64') });
    if (path.endsWith('/analysis-jobs/job-one/serials/')) {
      const serials = [
        { id: 'serial-0', serial_number: 'SN-001', decision: 'anomaly', has_unassessed: true,
          images_requested: Boolean(options.images), image_failures: 0,
          images: options.imageCount ? Array.from({ length: options.imageCount }, (_, index) => ({
            analysis_id: `image-${index}`, test_name: 'Current test', section_name: `Section ${index + 1}`, config_name: 'Current',
          })) : options.images ? [{ analysis_id: 'image-one', test_name: 'Current test', section_name: 'Start', config_name: 'Current' },
            { analysis_id: 'image-two', test_name: 'Current test', section_name: 'End', config_name: 'Current' }] : [] },
        { id: 'serial-1', serial_number: 'SN-002', decision: 'unassessed', has_unassessed: true,
          images_requested: Boolean(options.images), image_failures: options.images ? 1 : 0, images: [] },
        { id: 'serial-2', serial_number: 'SN-003', decision: 'normal', has_unassessed: false,
          images_requested: Boolean(options.images), image_failures: 0, images: [] },
      ];
      if (options.rankedReport) {
        serials.push({ id: 'serial-3', serial_number: 'SN-004', decision: 'anomaly', has_unassessed: false,
          images_requested: false, image_failures: 0, images: [] });
        for (let index = 5; index <= 62; index++) {
          serials.push({ id: `serial-${index - 1}`, serial_number: `SN-${String(index).padStart(3, '0')}`, decision: 'normal',
            has_unassessed: false, images_requested: false, image_failures: 0, images: [] });
        }
      }
      const rows = serials.filter((serial) => (!url.searchParams.get('search') || serial.serial_number.includes(url.searchParams.get('search')!))
        && matchesDecision(serial.decision, url.searchParams.get('decision')));
      const anomalousSections = (serial: typeof rows[number]) =>
        serial.id === 'serial-3' ? ['Start', 'End'] : serial.decision === 'anomaly' ? ['Start'] : [];
      if (url.searchParams.get('sort') === 'anomalous_sections') {
        rows.sort((a, b) => anomalousSections(b).length - anomalousSections(a).length);
      }
      const allRows = url.searchParams.get('all_rows') === 'true';
      return respond({
        ...paged((allRows ? rows : rows.slice(0, 20)).map((serial) => ({
          ...serial, test_count: 2, evaluated_tests: 1,
          tests: [
            { id: 'test-one', name: 'Current test', evaluated: true, status: serial.decision === 'anomaly' ? 'anomaly' : 'normal',
              total_sections: serial.id === 'serial-3' ? 2 : 1, anomalous_sections: anomalousSections(serial).length,
              sections_with_anomaly: anomalousSections(serial) },
            { id: 'test-two', name: 'Other test', evaluated: false, status: 'unconfigured', total_sections: 0,
              anomalous_sections: 0, sections_with_anomaly: [] },
          ],
        })), rows.length),
        summary: {
          total: serials.length,
          anomaly: serials.filter((serial) => serial.decision === 'anomaly').length,
          normal: serials.filter((serial) => serial.decision === 'normal').length,
          unassessed: serials.filter((serial) => serial.decision === 'unassessed').length,
        },
        tests: [{ test_id: 'test-one', test_name: 'Current test' }, { test_id: 'test-two', test_name: 'Other test' }],
      });
    }
    if (path.endsWith('/analysis-jobs/job-one/report/')) {
      const second = url.searchParams.get('device_run') === 'serial-1';
      return respond({ device_run: second ? 'serial-1' : 'serial-0', serial_number: second ? 'SN-002' : 'SN-001', tests: [{
        test_id: 'test-one', test_run: 'run', test_name: 'Current test', sample_rate_hz: 1000,
        signals: [{ id: 'current-definition', trace_id: 'signal', name: 'current_a', sample_count: 1001, error_message: '',
          points: Array.from({ length: 500 }, (_, index) => [index / 500, 1 + Math.sin(index / 20) * 0.5]) },
        { id: 'voltage-definition', trace_id: 'voltage', name: 'voltage_v', sample_count: 1001, error_message: '',
          points: [[0, 12], [1, 12]] }],
        sections: [{ id: 'item-0', analysis_id: 'analysis-0', name: 'Start', config_name: 'Current', status: 'succeeded',
          decision: second ? 'normal' : 'anomaly', threshold: 0.35, critical_threshold: 0.45, start_time_s: 0, end_time_s: 1, model: { algorithm_key: 'lstm_ae', version: 1 },
          window_count: 39, anomaly_count: second ? 0 : 3, max_score: second ? 0.2 : 0.5,
          anomaly_ranges: second ? [] : [[0.2, 0.4]], warning_ranges: second ? [] : [[0.2, 0.3]], critical_ranges: second ? [] : [[0.3, 0.4]] }],
      }, { test_id: 'test-two', test_run: 'other-run', test_name: 'Other test', sample_rate_hz: null, signals: [], sections: [{ id: 'item-44', name: '',
        config_name: '', analysis_id: null, status: 'unconfigured', decision: 'unassessed', threshold: null, critical_threshold: null, start_time_s: null,
        end_time_s: null, model: null, window_count: 0, anomaly_count: 0, max_score: null, anomaly_ranges: [], warning_ranges: [], critical_ranges: null }] }] });
    }
    if (/\/analysis-runs\/analysis-\d+\/windows\/$/.test(path)) return respond(paged([{ id: 1, start_time_s: 0, end_time_s: 0.05, score: 0.4, status: 'anomaly', severity: 'warning' },
      { id: 2, start_time_s: 0.05, end_time_s: 0.1, score: 0.5, status: 'anomaly', severity: 'critical' }]));
    if (/\/analysis-runs\/analysis-\d+\/$/.test(path)) return respond({ id: 'analysis-0', config_name: 'Current', section_name: 'Start', status: 'succeeded',
      threshold: 0.35, critical_threshold: 0.45, window_count: 39, anomaly_count: 3, settings_snapshot: { model: { algorithm_key: 'lstm_ae', version: 1 }, inputs: [{ signal_name: 'current_a' }] } });
    return respond({}, 404);
  });
  return { requests, posts, release, finish: () => { complete = true; },
    advance: (count: number) => { completedCount = count; }, setRoles: (permissions: string[]) => { roles = permissions; } };
}

test('serial details have measurement actions without standalone anomaly analysis', async ({ page }) => {
  const api = await mockBatchApi(page);
  await page.goto('/serial-batches/batch/serials/serial-0');
  await expect(page.getByRole('region', { name: 'Results for Current test', exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole('button', { name: 'Plot signals', exact: true })).toBeEnabled();
  await expect(page.getByRole('button', { name: 'PDF report', exact: true })).toBeEnabled();
  await expect(page.getByRole('button', { name: 'Anomaly detection', exact: true })).toHaveCount(0);
  expect(api.requests.filter((url) => /analysis-runs|section-model-configs/.test(url))).toEqual([]);
  expect(api.posts).toHaveLength(0);
});

for (const tab of ['Report', 'Sections']) {
  test(`loads ${tab} when the initial job detail fails`, async ({ page }) => {
    const api = await mockBatchApi(page, { saved: true });
    const sections = () => api.requests.filter((url) => url.includes('/job-one/items/'));
    await page.route('**/analysis-jobs/job-one/', (route) => route.fulfill({
      status: 503, json: { detail: 'Job progress is temporarily unavailable.' },
    }));
    await page.goto('/serial-batches/batch/analysis');
    const progressError = page.getByText('Job progress is temporarily unavailable.', { exact: true });
    await expect(progressError).toBeVisible({ timeout: 30_000 });
    expect(sections()).toHaveLength(0);
    if (tab === 'Report') {
      await expect(page.getByRole('region', { name: 'Batch report', exact: true }).getByText('SN-001', { exact: true })).toBeVisible();
      expect(api.requests.filter((url) => url.includes('/job-one/serials/'))).toHaveLength(1);
    } else {
      await page.getByRole('tab', { name: 'Sections', exact: true }).click();
      const section = page.getByRole('tabpanel').getByRole('row', { name: /SN-001 Current test/ });
      await expect(section.getByRole('link', { name: 'SN-001', exact: true })).toBeVisible();
      expect(sections()).toHaveLength(1);
    }
    await expect(progressError).toBeVisible();
  });
}

test('polls progress without reloading the active report at each progress update', async ({ page }) => {
  const api = await mockBatchApi(page, { saved: true, running: true });
  const reports = () => api.requests.filter((url) => url.includes('/job-one/serials/'));
  await page.goto('/serial-batches/batch/analysis');
  const report = page.getByRole('region', { name: 'Batch report', exact: true });
  await expect(report.getByText('SN-001', { exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByText('10 / 45', { exact: true })).toBeVisible();
  await expect.poll(() => reports().length).toBe(1);
  api.advance(11);
  await expect(page.getByText('11 / 45', { exact: true })).toBeVisible();
  api.advance(12);
  await expect(page.getByText('12 / 45', { exact: true })).toBeVisible();
  expect(reports()).toHaveLength(1);
  await report.getByRole('button', { name: 'Refresh report' }).click();
  await expect.poll(() => reports().length).toBe(2);
  api.finish();
  await expect(page.getByText('45 / 45', { exact: true })).toBeVisible();
  await expect.poll(() => reports().length).toBe(3);
});

test('fetches sections only while their tab is visible and progress has changed', async ({ page }) => {
  const api = await mockBatchApi(page, { saved: true, running: true });
  const details = () => api.requests.filter((url) => url.endsWith('/job-one/'));
  const sections = () => api.requests.filter((url) => url.includes('/job-one/items/'));
  const reports = () => api.requests.filter((url) => url.includes('/job-one/serials/'));
  await page.goto('/serial-batches/batch/analysis');
  await expect(page.getByRole('region', { name: 'Batch report', exact: true }).getByText('SN-001', { exact: true }))
    .toBeVisible({ timeout: 30_000 });
  await expect.poll(() => details().length).toBeGreaterThan(1);
  expect(sections()).toHaveLength(0);

  await page.getByRole('tab', { name: 'Sections', exact: true }).click();
  await expect.poll(() => sections().length).toBe(1);
  const before = details().length;
  await expect.poll(() => details().length).toBeGreaterThan(before + 1);
  expect(sections()).toHaveLength(1);
  api.advance(13);
  await expect(page.getByText('13 / 45', { exact: true })).toBeVisible();
  await expect.poll(() => sections().length).toBe(2);
  expect(reports()).toHaveLength(1);
  api.finish();
  await expect(page.getByText('45 / 45', { exact: true })).toBeVisible();
  await expect.poll(() => sections().length).toBe(3);
  expect(reports()).toHaveLength(1);
  await page.getByRole('tab', { name: 'Report', exact: true }).click();
  await expect.poll(() => reports().length).toBe(2);
});

test('shows all report rows on one page and can sort by anomalous sections', async ({ page }) => {
  await mockBatchApi(page, { saved: true, rankedReport: true });
  await page.goto('/serial-batches/batch/analysis');
  const report = page.getByRole('region', { name: 'Batch report', exact: true });
  const rows = report.getByRole('table').getByRole('row');
  await expect(rows.nth(1)).toContainText('SN-001', { timeout: 30_000 });
  await expect(rows.nth(3)).toContainText('SN-003');
  await expect(rows.nth(3)).toContainText('Normal');
  await expect(rows).toHaveCount(63);
  await expect(rows.last()).toContainText('SN-062');
  await expect(report.getByTitle('Next Page')).toHaveCount(0);
  const sort = report.getByRole('combobox', { name: 'Report sort' });
  const sortMenu = page.locator('.ant-select-dropdown:visible');
  const expectFullSortLabels = async () => {
    for (const label of ['Most anomalous sections', 'Most anomalous tests']) {
      const option = sortMenu.getByText(label, { exact: true });
      await expect(option).toBeVisible();
      await expect.poll(() => option.evaluate((element) => element.scrollWidth <= element.clientWidth)).toBe(true);
    }
  };
  await sort.click();
  await expectFullSortLabels();
  await sortMenu.getByText('Most anomalous sections', { exact: true }).click();
  await expect(rows.nth(1)).toContainText('SN-004');
  await expect(report.getByRole('row').filter({ hasText: 'SN-003' })).toBeVisible();
  await report.getByRole('combobox', { name: 'Report status filter' }).click();
  await page.getByText('Needs review', { exact: true }).click();
  await expect(report.getByRole('row').filter({ hasText: 'SN-003' })).toHaveCount(0);
  await page.setViewportSize({ width: 390, height: 844 });
  await sort.click();
  await expectFullSortLabels();
});

test('opens anomaly images in new tabs and remembers each opened image after reload', async ({ page }) => {
  const api = await mockBatchApi(page, { images: true });
  await page.goto('/serial-batches/batch/analysis');
  const checkbox = page.getByRole('checkbox', { name: 'Generate anomaly images' });
  const normals = page.getByRole('checkbox', { name: 'Generate normal images' });
  await expect(checkbox).toBeVisible({ timeout: 30_000 });
  await expect(checkbox).toBeChecked();
  await expect(normals).not.toBeChecked();
  await expect(page.getByRole('button', { name: 'Run batch analysis' })).toBeEnabled();
  await normals.check();
  await page.getByRole('button', { name: 'Run batch analysis' }).click();
  await expect.poll(() => api.posts.length).toBe(1);
  expect(api.posts).toEqual([{ batch: 'batch', tests: ['test-one', 'test-two', 'test-three'], generate_images: true, generate_normal_images: true }]);
  api.finish();
  api.release();
  const first = page.getByRole('link', { name: 'Current test / Start / Current', exact: true });
  const second = page.getByRole('link', { name: 'Current test / End / Current', exact: true });
  await expect(first).toHaveAttribute('title', /Not opened$/);
  await expect(page.getByRole('row').filter({ hasText: 'SN-003' })).toBeVisible();
  await expect(first).toHaveAttribute('target', '_blank');
  await expect(first).toHaveAttribute('rel', 'noopener noreferrer');
  await expect(first).toHaveCSS('color', 'rgb(207, 19, 34)');
  const opening = page.waitForEvent('popup');
  await first.click();
  const image = await opening;
  await image.waitForLoadState();
  expect(image.url()).toMatch(/image\/\?analysis=image-one$/);
  expect(await image.evaluate(() => window.opener)).toBeNull();
  await expect(image.locator('img')).toBeVisible();
  await image.close();
  await page.mouse.move(0, 0);
  await expect(first).toHaveAttribute('title', / - Opened$/);
  await expect(first).toHaveCSS('color', 'rgb(102, 112, 133)');
  await expect(first.locator('.anticon-check')).toBeVisible();
  await expect(second).toHaveAttribute('title', /Not opened$/);
  await expect(page.locator('.ant-image-preview')).toHaveCount(0);
  await expect.poll(() => api.requests.some((url) => url.includes('/image/?analysis=image-one'))).toBe(true);
  expect(api.posts).toHaveLength(1);
  await page.reload();
  await expect(first).toHaveAttribute('title', / - Opened$/, { timeout: 30_000 });
  await expect(second).toHaveAttribute('title', /Not opened$/);
  const middleOpening = page.context().waitForEvent('page');
  await second.click({ button: 'middle' });
  const secondImage = await middleOpening;
  await secondImage.waitForLoadState();
  expect(secondImage.url()).toMatch(/image\/\?analysis=image-two$/);
  await secondImage.close();
  await expect(second).toHaveAttribute('title', / - Opened$/);
  await page.reload();
  await expect(first).toHaveAttribute('title', / - Opened$/, { timeout: 30_000 });
  await expect(second).toHaveAttribute('title', / - Opened$/);
  expect(api.posts).toHaveLength(1);
  await expect(page.getByText('Image generation failed (1)', { exact: true })).toBeVisible();
});

test('image links still open by keyboard when browser history storage is unavailable', async ({ page }) => {
  const api = await mockBatchApi(page, { saved: true, images: true });
  await page.addInitScript(() => {
    const original = Storage.prototype.setItem;
    Storage.prototype.setItem = function (key, value) {
      if (key.startsWith('anomaly-images-opened:')) throw new DOMException('Storage disabled', 'SecurityError');
      return original.call(this, key, value);
    };
  });
  await page.goto('/serial-batches/batch/analysis');
  const link = page.getByRole('link', { name: 'Current test / Start / Current', exact: true });
  await expect(link).toBeVisible({ timeout: 30_000 });
  await link.focus();
  const opening = page.waitForEvent('popup');
  await page.keyboard.press('Enter');
  const image = await opening;
  await image.waitForLoadState();
  expect(image.url()).toMatch(/image\/\?analysis=image-one$/);
  await image.close();
  await expect(link).toHaveAttribute('title', / - Opened$/);
  expect(api.posts).toHaveLength(0);
});

test('keeps a hundred anomaly images compact while every image remains accessible', async ({ page }) => {
  const api = await mockBatchApi(page, { saved: true, images: true, imageCount: 100 });
  await page.goto('/serial-batches/batch/analysis');
  const row = page.getByRole('row').filter({ hasText: 'SN-001' });
  await expect(row.locator('.batch-report-image-link')).toHaveCount(3, { timeout: 30_000 });
  await expect(row.getByRole('link', { name: 'Current test / Section 1 / Current', exact: true })).toHaveText('Current test / Section 1');
  expect((await row.boundingBox())!.height).toBeLessThan(150);
  await row.getByRole('button', { name: 'Show 97 more images', exact: true }).click();
  const more = row.getByRole('region', { name: 'More anomaly images', exact: true });
  await expect(more).toBeVisible();
  expect((await more.boundingBox())!.height).toBeLessThanOrEqual(160);
  await expect(more.locator('a')).toHaveCount(97);
  expect(api.requests.some(url => url.includes('/image/'))).toBe(false);
  const last = more.getByRole('link', { name: 'Current test / Section 100 / Current', exact: true });
  const opening = page.waitForEvent('popup');
  await last.click();
  const image = await opening;
  await image.waitForLoadState();
  expect(image.url()).toMatch(/image\/\?analysis=image-99$/);
  await image.close();
  await expect(last).toHaveAttribute('title', / - Opened$/);
  await row.getByRole('button', { name: 'Show fewer images', exact: true }).click();
  await expect(more).toHaveCount(0);
  await expect(row.locator('.batch-report-image-link')).toHaveCount(3);
  await row.getByRole('button', { name: 'Show 97 more images', exact: true }).click();
  await expect(last).toHaveAttribute('title', / - Opened$/);
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  expect(api.posts).toHaveLength(0);
});

test('downloads a PDF only for the chosen serial on demand from the dashboard and chart page', async ({ page }) => {
  const api = await mockBatchApi(page, { saved: true });
  await page.goto('/serial-batches/batch/analysis');
  const dashboard = page.getByRole('main', { name: 'Batch anomaly detection', exact: true });
  const first = dashboard.getByRole('button', { name: 'Download PDF for SN-001', exact: true });
  await expect(first).toBeVisible({ timeout: 30_000 });
  expect(api.requests.some((url) => url.includes('/pdf/'))).toBe(false);
  for (const [serial, id] of [['SN-001', 'serial-0'], ['SN-002', 'serial-1']]) {
    const downloading = page.waitForEvent('download');
    await dashboard.getByRole('button', { name: `Download PDF for ${serial}`, exact: true }).click();
    const download = await downloading;
    expect(download.suggestedFilename()).toBe(`${serial}-anomaly-report.pdf`);
    expect(api.requests.filter((url) => url.endsWith(`/pdf/?device_run=${id}`))).toHaveLength(1);
  }
  await dashboard.getByRole('row').filter({ hasText: 'SN-001' }).getByRole('link', { name: 'Open all charts', exact: true }).click();
  const report = page.getByRole('main', { name: 'Batch anomaly report', exact: true });
  const button = report.getByRole('button', { name: 'Download PDF for SN-001', exact: true });
  await expect(button).toBeVisible();
  await page.route('**/analysis-jobs/job-one/pdf/**', route => route.fulfill({ status: 503,
    json: { detail: 'PDF service temporarily unavailable.' } }));
  await button.click();
  await expect(page.getByText('PDF service temporarily unavailable.', { exact: true })).toBeVisible();
  await expect(button).toBeEnabled();
  await page.unroute('**/analysis-jobs/job-one/pdf/**');
  const downloading = page.waitForEvent('download');
  await button.click();
  expect((await downloading).suggestedFilename()).toBe('SN-001-anomaly-report.pdf');
  expect(api.requests.filter((url) => url.endsWith('/pdf/?device_run=serial-0'))).toHaveLength(2);
  expect(api.posts).toHaveLength(0);
  expect(api.requests.some((url) => url.includes('/image/'))).toBe(false);
});

test('runs all tests once, polls progress, reopens history and reviews filtered results in the app', async ({ page }) => {
  const api = await mockBatchApi(page, { paginateReview: true });
  await page.goto('/serial-batches/batch');
  await expect(page.getByRole('button', { name: 'Anomaly detection', exact: true })).toBeVisible({ timeout: 30_000 });
  expect(api.requests.filter((url) => url.includes('analysis-jobs'))).toEqual([]);
  await page.getByRole('button', { name: 'Anomaly detection', exact: true }).click();
  const drawer = page.getByRole('main', { name: 'Batch anomaly detection', exact: true });
  const run = drawer.getByRole('button', { name: 'Run batch analysis', exact: true });
  await expect(run).toBeEnabled();
  await run.click();
  await expect(run).toBeDisabled();
  await expect.poll(() => api.posts.length).toBe(1);
  api.release();
  await expect(drawer.getByText('10 / 45', { exact: true })).toBeVisible();
  await expect(run).toBeDisabled();
  expect(api.posts).toEqual([{ batch: 'batch', tests: ['test-one', 'test-two', 'test-three'], generate_images: true, generate_normal_images: false }]);
  await expect.poll(() => api.requests.filter((url) => url.endsWith('/job-one/')).length).toBeGreaterThan(1);
  await drawer.getByRole('button', { name: 'Back to batch', exact: true }).click();
  api.finish();
  await page.getByRole('button', { name: 'Anomaly detection', exact: true }).click();
  await expect(drawer.getByText('45 / 45', { exact: true })).toBeVisible();
  await expect(run).toBeEnabled();
  expect(api.posts).toHaveLength(1);
  await drawer.getByRole('tab', { name: 'Sections', exact: true }).click();
  await drawer.getByRole('combobox', { name: 'Batch result filter' }).click();
  await drawer.getByRole('combobox', { name: 'Batch result filter' }).press('ArrowDown');
  await drawer.getByRole('combobox', { name: 'Batch result filter' }).press('Enter');
  await expect.poll(() => api.requests.some((url) => url.includes('decision=anomaly'))).toBe(true);
  await expect(drawer.getByRole('row').filter({ hasText: 'SN-001' })).toHaveCount(1);
  await drawer.getByRole('button', { name: 'Expand row', exact: true }).click();
  const sectionResults = drawer.getByRole('region', { name: 'Analysis results', exact: true });
  await expect(sectionResults).toBeVisible();
  await expect(sectionResults.getByText('Threshold 2', { exact: false })).toContainText('0.45');
  await expect(sectionResults.getByText('Warning', { exact: true })).toBeVisible();
  await expect(sectionResults.getByText('Critical', { exact: true })).toBeVisible();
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
  await page.evaluate(() => scrollTo(0, 0));
  await drawer.getByRole('tab', { name: 'Report', exact: true }).click();
  await expect(drawer.getByRole('columnheader', { name: 'Coverage', exact: true })).toBeVisible();
  await page.screenshot({ path: test.info().outputPath('batch-analysis-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await expect.poll(async () => {
    const bounds = await drawer.boundingBox();
    return Boolean(bounds && bounds.x >= 0 && bounds.x + bounds.width <= 391);
  }).toBe(true);
  await page.evaluate(() => scrollTo(0, 0));
  await expect(run).toBeInViewport();
  await page.screenshot({ path: test.info().outputPath('batch-analysis-mobile.png'), fullPage: true });
});

test('sends a selected test and handles another user starting the same batch without retrying', async ({ page }) => {
  const api = await mockBatchApi(page, { conflict: true });
  await page.goto('/serial-batches/batch');
  await page.getByRole('button', { name: 'Anomaly detection', exact: true }).click();
  const drawer = page.getByRole('main', { name: 'Batch anomaly detection', exact: true });
  await expect(drawer.getByRole('button', { name: 'Run batch analysis', exact: true })).toBeEnabled();
  await drawer.getByRole('checkbox', { name: 'All tests', exact: true }).uncheck();
  const tests = drawer.getByRole('combobox', { name: 'Tests to analyze' });
  await tests.fill('Current test');
  await tests.press('Enter');
  await tests.press('Escape');
  await drawer.getByRole('button', { name: 'Run batch analysis', exact: true }).click();
  api.release();
  await expect(drawer.getByRole('alert')).toContainText('already has an active analysis');
  await expect(drawer.getByText('10 / 45', { exact: true })).toBeVisible();
  expect(api.posts).toEqual([{ batch: 'batch', tests: ['test-one'], generate_images: true, generate_normal_images: false }]);
  await drawer.getByRole('button', { name: 'Refresh batch history' }).click();
  await expect(drawer.getByRole('button', { name: 'Run batch analysis', exact: true })).toBeDisabled();
  expect(api.posts).toHaveLength(1);
});

test('queues multiple selected tests in one request and shows their saved names', async ({ page }) => {
  const api = await mockBatchApi(page);
  await page.goto('/serial-batches/batch/analysis');
  const workspace = page.getByRole('main', { name: 'Batch anomaly detection', exact: true });
  await workspace.getByRole('checkbox', { name: 'All tests', exact: true }).uncheck();
  const run = workspace.getByRole('button', { name: 'Run batch analysis', exact: true });
  await expect(run).toBeDisabled();
  const tests = workspace.getByRole('combobox', { name: 'Tests to analyze' });
  await tests.fill('Current test');
  await tests.press('Enter');
  await tests.fill('Other test');
  await tests.press('Enter');
  await tests.press('Escape');
  await run.click();
  await expect.poll(() => api.posts).toEqual([
    { batch: 'batch', tests: ['test-one', 'test-two'], generate_images: true, generate_normal_images: false },
  ]);
  api.release();
  await expect(workspace.getByRole('region', { name: 'Batch analysis results' })
    .getByText('Current test, Other test', { exact: true })).toBeVisible();
});

test('read-only permissions show saved results without execution controls or unauthorized details', async ({ page }) => {
  const base = ['devices.view_measurementbatch'];
  const api = await mockBatchApi(page, { saved: true, permissions: [...base, 'algorithms.view_analysisjob', 'algorithms.view_analysisjobtask'] });
  await page.goto('/serial-batches/batch');
  await page.getByRole('button', { name: 'Anomaly detection', exact: true }).click();
  const drawer = page.getByRole('main', { name: 'Batch anomaly detection', exact: true });
  await expect(drawer.getByRole('row').filter({ hasText: 'SN-001' }).first()).toBeVisible();
  await expect(drawer.getByRole('button', { name: 'Run batch analysis', exact: true })).toHaveCount(0);
  await expect(drawer.getByRole('button', { name: 'Expand row', exact: true })).toHaveCount(0);
  await expect(drawer.getByRole('button', { name: /^Download PDF for/ })).toHaveCount(0);
  expect(api.requests.some((url) => url.includes('/options/'))).toBe(false);
  expect(api.posts).toHaveLength(0);
  api.setRoles(base);
  await page.reload();
  await expect(page.getByText('You do not have access to batch analysis.', { exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole('region', { name: 'Batch analysis results', exact: true })).toHaveCount(0);
  await page.goto('/serial-batches/batch');
  await expect(page.getByRole('region', { name: 'Batch overview', exact: true })).toBeVisible({ timeout: 30_000 });
  await expect(page.getByRole('button', { name: 'Anomaly detection', exact: true })).toHaveCount(0);
});

test('shows saved report fields with the shared chart and existing mouse controls', async ({ page }) => {
  const api = await mockBatchApi(page, { saved: true });
  const errors: string[] = [];
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto('/serial-batches/batch/analysis');
  const workspace = page.getByRole('main', { name: 'Batch anomaly detection', exact: true });
  await expect(workspace.getByRole('button', { name: 'Run batch analysis', exact: true })).toBeEnabled({ timeout: 30_000 });
  await expect(workspace.getByRole('columnheader', { name: 'Coverage', exact: true })).toBeVisible();
  const row = workspace.getByRole('row').filter({ hasText: 'SN-001' });
  await expect(row).toContainText('1/2 evaluated tests');
  await expect(row).toContainText('Current test: 1/1');
  await expect(row.getByRole('link')).toHaveCount(1);
  await row.getByRole('link', { name: 'Open all charts', exact: true }).click();
  const report = page.getByRole('main', { name: 'Batch anomaly report', exact: true });
  await expect(report.getByText(/Serial Number: SN-001/)).toBeVisible({ timeout: 30_000 });
  const chart = report.getByRole('img', { name: 'Signal chart', exact: true });
  await expect(chart.locator('canvas')).toBeVisible();
  const humidity = report.getByRole('button', { name: 'humidity_pct', exact: true });
  await expect(humidity).toHaveAttribute('aria-pressed', 'false');
  await expect(report.getByRole('button', { name: 'Change test', exact: true })).toBeVisible();
  await expect(report.getByRole('button', { name: 'Change test', exact: true }).getByText('Current test', { exact: true }))
    .toHaveCSS('color', 'rgb(207, 19, 34)');
  await expect(report.getByRole('tablist')).toHaveCount(0);
  const bands = await chart.locator('canvas').first().evaluate((element) => {
    const canvas = element as HTMLCanvasElement;
    const ratio = canvas.width / canvas.clientWidth;
    const pixel = (fraction: number) => Array.from(canvas.getContext('2d')!.getImageData(
      Math.round((84 + (canvas.clientWidth - 108) * fraction) * ratio), Math.round(canvas.height / 2), 1, 1).data);
    return { warning: pixel(0.25), critical: pixel(0.35) };
  });
  expect(bands.warning[0] - bands.warning[2]).toBeGreaterThan(20);
  expect(bands.critical[0] - bands.critical[1]).toBeGreaterThan(15);
  await expect(report.getByRole('button', { name: 'current_a', exact: true })).toHaveAttribute('aria-pressed', 'true');
  const voltage = report.getByRole('button', { name: 'voltage_v', exact: true });
  await expect(voltage).toHaveAttribute('aria-pressed', 'true');
  await humidity.click();
  await expect(humidity).toHaveAttribute('aria-pressed', 'true');
  await voltage.click();
  await expect(voltage).toHaveAttribute('aria-pressed', 'false');
  await voltage.click();
  await report.getByRole('button', { name: 'Hide all', exact: true }).click();
  await expect(report.getByText('No signals visible', { exact: true })).toBeVisible();
  await report.getByRole('button', { name: 'Show all', exact: true }).click();
  await expect(voltage).toHaveAttribute('aria-pressed', 'true');
  await expect(humidity).toHaveAttribute('aria-pressed', 'true');
  await humidity.click();
  const visibleTime = report.getByLabel('Visible time range');
  const fullRange = await visibleTime.innerText();
  const box = (await chart.boundingBox())!;
  const clickNearCurrent = async (time: number) => {
    const value = 1 + Math.sin(time * 1000 / 20) * 0.5;
    const padding = (12.25 - 0.5) * 0.06;
    const chartX = box.x + 84 + (box.width - 108) * time;
    const chartY = box.y + 60 + (box.height - 116) * (12.25 + padding - value) / (12.25 - 0.5 + 2 * padding);
    await page.mouse.move(chartX, chartY + 6);
    await expect(report.getByRole('tooltip', { name: 'Signal coordinates' })).toHaveCount(0);
    await page.keyboard.down('Shift');
    await page.mouse.click(chartX, chartY + 6);
    await page.keyboard.up('Shift');
  };
  const measurement = report.getByRole('region', { name: 'Signal measurement' });
  await clickNearCurrent(0.25);
  await expect(measurement).toContainText('current_a');
  await expect(report.getByRole('slider', { name: 'Measurement point A', exact: true })).toBeVisible();
  await clickNearCurrent(0.35);
  await expect(report.getByRole('slider', { name: 'Measurement point B', exact: true })).toBeVisible();
  await page.keyboard.press('Escape');
  await expect(measurement).toHaveCount(0);
  await page.mouse.move(box.x + box.width * 0.3, box.y + 180);
  await page.mouse.down();
  await page.mouse.move(box.x + box.width * 0.6, box.y + 200, { steps: 5 });
  await expect(report.locator('.signal-chart-selection')).toBeVisible();
  await page.mouse.up();
  await expect(report.locator('.signal-chart-selection')).toHaveCount(0);
  await expect(visibleTime).not.toHaveText(fullRange);
  const boxedRange = await visibleTime.innerText();
  await page.mouse.move(box.x + box.width * 0.5, box.y + 190);
  await page.mouse.down({ button: 'right' });
  await page.mouse.move(box.x + box.width * 0.55, box.y + 190, { steps: 5 });
  await page.mouse.up({ button: 'right' });
  await expect(visibleTime).not.toHaveText(boxedRange);
  const pannedRange = await visibleTime.innerText();
  await page.mouse.wheel(0, -100);
  await expect(visibleTime).not.toHaveText(pannedRange);
  await page.mouse.dblclick(box.x + box.width * 0.5, box.y + 190);
  await expect(visibleTime).toHaveText(fullRange);
  await page.mouse.wheel(0, -100);
  await expect(visibleTime).not.toHaveText(fullRange);
  await page.mouse.wheel(0, 100);
  await expect(visibleTime).toHaveText(fullRange);
  await page.screenshot({ path: test.info().outputPath('serial-report-desktop.png'), fullPage: true });
  await page.setViewportSize({ width: 390, height: 844 });
  await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await expect(chart.locator('canvas')).toBeVisible();
  await page.screenshot({ path: test.info().outputPath('serial-report-mobile.png'), fullPage: true });
  await report.getByRole('button', { name: 'Change test', exact: true }).click();
  await expect(report.getByRole('menuitem', { name: 'Current test', exact: true }).getByText('Current test', { exact: true }))
    .toHaveCSS('color', 'rgb(207, 19, 34)');
  await expect(report.getByRole('menuitem', { name: 'Other test', exact: true }).getByText('Other test', { exact: true }))
    .not.toHaveCSS('color', 'rgb(207, 19, 34)');
  await report.getByRole('menuitem', { name: 'Other test', exact: true }).click();
  await expect(report.getByRole('status')).toContainText('No model is configured');
  const pressure = report.getByRole('button', { name: 'pressure_bar', exact: true });
  await expect(pressure).toHaveAttribute('aria-pressed', 'false');
  await pressure.click();
  await expect(pressure).toHaveAttribute('aria-pressed', 'true');
  await expect(report.getByRole('button', { name: 'Change test', exact: true }).getByText('Other test', { exact: true }))
    .not.toHaveCSS('color', 'rgb(207, 19, 34)');
  await report.getByRole('button', { name: 'Change test', exact: true }).click();
  await report.getByRole('menuitem', { name: 'Current test', exact: true }).click();
  await expect(chart.locator('canvas')).toBeVisible();
  await expect(humidity).toHaveAttribute('aria-pressed', 'false');
  expect(api.requests.filter((url) => url.endsWith('/test-runs/run/signals/signal/'))).toHaveLength(1);
  expect(api.requests.filter((url) => url.endsWith('/test-runs/run/signals/voltage/'))).toHaveLength(1);
  expect(api.requests.filter((url) => url.endsWith('/test-runs/run/signals/unrelated/'))).toHaveLength(1);
  await report.getByRole('button', { name: 'Back to dashboard', exact: true }).click();
  await workspace.getByRole('row').filter({ hasText: 'SN-002' }).getByRole('link', { name: 'Open all charts', exact: true }).click();
  await expect(report.getByText(/Serial Number: SN-002/)).toBeVisible();
  await expect(report.getByRole('button', { name: 'Change test', exact: true }).getByText('Current test', { exact: true }))
    .not.toHaveCSS('color', 'rgb(207, 19, 34)');
  await page.reload();
  await expect(report.getByText(/Serial Number: SN-002/)).toBeVisible({ timeout: 30_000 });
  expect(api.posts).toHaveLength(0);
  expect(errors).toEqual([]);
});
