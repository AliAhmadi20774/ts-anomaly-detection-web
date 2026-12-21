import { expect, test } from '@playwright/test';

test('expands the section preview and preserves its view on exit', async ({ page }) => {
  await page.route('**/backend/api/**', async (route) => {
    const { pathname: path, searchParams } = new URL(route.request().url());
    const respond = (data: unknown) => route.fulfill({ status: 200, json: data });
    const list = (results: unknown[]) => respond({ count: results.length, next: null, previous: null, results });
    if (path.endsWith('/auth/me/')) return respond({ id: 1, username: 'tester', is_superuser: true, permissions: [] });
    if (path.endsWith('/device-types/')) return list([{ id: 'pump', name: 'Demo Pump Station' }]);
    if (path.endsWith('/test-definitions/')) return list([{
      id: 'load', name: 'Pump Load Cycle', device_type: 'pump', device_type_name: 'Demo Pump Station', sample_rate_hz: 1000,
    }]);
    if (path.endsWith('/test-sections/reorder/') && searchParams.get('test') === 'load') return respond([{
      id: 'prime', test: 'load', name: 'Start and prime', start_sample: 0, end_sample: 2048, position: 0, configuration_count: 0,
    }]);
    if (path.endsWith('/test-runs/')) return list([{ id: 'run', device_serial_number: 'PUMP-LOT-073', sample_rate_hz: 1000 }]);
    if (path.endsWith('/test-runs/run/signals/')) return respond([
      { id: 'current', name: 'current_a', sample_count: 6144 }, { id: 'speed', name: 'speed_rpm', sample_count: 6144 },
    ]);
    if (path.endsWith('/test-runs/run/signals/current/')) return respond({ id: 'current', name: 'current_a', samples: Array.from({ length: 6144 }, (_, index) => index / 1000) });
    if (path.endsWith('/test-runs/run/signals/speed/')) return respond({ id: 'speed', name: 'speed_rpm', samples: Array.from({ length: 6144 }, (_, index) => index / 2) });
    return route.fulfill({ status: 404, json: {} });
  });

  await page.goto('/test-definitions');
  await page.getByRole('row', { name: /Pump Load Cycle/ }).getByRole('button', { name: 'Sections', exact: true }).click();
  const drawer = page.getByRole('dialog', { name: 'Test sections: Pump Load Cycle' });
  const plot = drawer.getByRole('img', { name: 'Signal chart', exact: true });
  const expand = drawer.getByRole('button', { name: 'Fullscreen', exact: true });
  await expect(plot.locator('canvas')).toBeVisible();
  await expand.scrollIntoViewIfNeeded();
  const speed = drawer.getByRole('button', { name: 'speed_rpm' });
  await speed.click();
  const normal = (await plot.boundingBox())!;
  await expect(drawer.getByLabel('Visible time range')).toHaveCount(0);
  const timeline = drawer.getByRole('region', { name: 'Section timeline' });
  const section = timeline.getByRole('button', { name: /Start and prime/ });
  const band = section.locator('.signal-section-range');
  await expect(band).toBeVisible();
  const sectionFraction = async () => (await band.boundingBox())!.width / (await timeline.boundingBox())!.width;
  const initialFraction = await sectionFraction();
  await page.mouse.move(normal.x + normal.width / 2, normal.y + normal.height / 2);
  await page.mouse.wheel(0, -100);
  await expect.poll(sectionFraction).toBeLessThan(initialFraction - 0.01);
  const zoomedFraction = await sectionFraction();

  await expand.click();
  const exit = drawer.getByRole('button', { name: 'Exit fullscreen' });
  await expect(exit).toBeVisible();
  await expect.poll(async () => (await plot.boundingBox())?.width).toBeGreaterThan(normal.width);
  await expect.poll(async () => (await plot.boundingBox())?.height).toBeGreaterThan(normal.height);
  await expect.poll(sectionFraction).toBeCloseTo(zoomedFraction, 3);
  await expect(speed).toHaveAttribute('aria-pressed', 'false');
  await section.hover();
  await expect(drawer.getByRole('tooltip', { name: /Start and prime/ })).toBeVisible();

  await page.keyboard.press('Escape');
  await expect(expand).toBeVisible();
  await expect.poll(async () => (await plot.boundingBox())?.width).toBe(normal.width);
  await expect.poll(sectionFraction).toBeCloseTo(zoomedFraction, 3);
  await expect(speed).toHaveAttribute('aria-pressed', 'false');

  await expand.click();
  await exit.click();
  await expect(expand).toBeVisible();
  await expect(drawer).toBeVisible();
});
