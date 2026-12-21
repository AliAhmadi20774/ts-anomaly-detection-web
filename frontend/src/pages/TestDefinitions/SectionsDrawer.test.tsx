import { afterEach, expect, it, vi } from 'vitest';
import { page, userEvent } from 'vitest/browser';
import { render } from 'vitest-browser-react';
import SectionsDrawer from './SectionsDrawer';

vi.mock('@/components/SignalChart', () => ({ default: () => null }));

const test = { id: 'test', name: 'Pressure', device_type: 'device', device_type_name: 'Tester', sample_rate_hz: 100 };
const user = {
  id: 1, username: 'editor', name: 'Editor', is_superuser: false,
  permissions: ['algorithms.change_testsection'],
};
const rows = ['Hold', 'Release'].map((name, position) => ({
  id: String(position), test: test.id, name, position,
  start_sample: position * 9, end_sample: (position + 1) * 9, configuration_count: 0,
}));

function mockSections(rejectSave = false) {
  let saved = rows;
  const fetchMock = vi.fn(async (_url: string, init?: RequestInit) => {
    if (init?.method !== 'PATCH') return Response.json(saved);
    if (rejectSave) return Response.json({ detail: 'The section list has changed.' }, { status: 409 });
    saved = [{ ...rows[1], position: 0 }, { ...rows[0], position: 1 }];
    return Response.json(saved);
  });
  vi.stubGlobal('fetch', fetchMock);
  return fetchMock;
}

afterEach(() => vi.unstubAllGlobals());

it('previews a move and saves the full changed order in one request', async () => {
  const fetchMock = mockSections();
  const screen = await render(<SectionsDrawer test={test} user={user} onClose={vi.fn()} />);
  const down = screen.getByRole('button', { name: 'Move Hold down' });
  await expect.element(down, { timeout: 2000 }).toBeEnabled();
  (down.element() as HTMLButtonElement).focus();
  await userEvent.keyboard('{Enter}');
  await expect.element(screen.getByText('Position 0 · Samples [9, 18)')).toBeVisible();
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(0);
  await screen.getByRole('button', { name: 'Save order' }).click();
  await expect.element(screen.getByRole('button', { name: 'Save order' })).not.toBeInTheDocument();
  const updates = fetchMock.mock.calls.filter(([, init]) => init?.method === 'PATCH');
  expect(updates).toHaveLength(1);
  expect(updates[0][0]).toBe('/backend/api/test-sections/reorder/');
  expect(JSON.parse(String(updates[0][1]?.body))).toEqual({
    test: test.id, previous_order: ['0', '1'], section_ids: ['1', '0'],
  });
  await expect.element(screen.getByText('Position 0 · Samples [9, 18)')).toBeVisible();
});

it('allows dragging a section and discarding the preview without a write', async () => {
  const fetchMock = mockSections();
  const screen = await render(<SectionsDrawer test={test} user={user} onClose={vi.fn()} />);
  const handle = screen.getByTitle('Drag Hold');
  await expect.element(handle).toHaveAttribute('draggable', 'true');
  await handle.dropTo(screen.getByText('Release', { exact: true }));
  await expect.element(screen.getByText('Position 0 · Samples [9, 18)')).toBeVisible();
  await screen.getByRole('button', { name: 'Cancel changes' }).click();
  await expect.element(screen.getByText('Position 0 · Samples [0, 9)')).toBeVisible();
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(0);
});

it('keeps unsaved changes visible after a failed save and lets the user reload', async () => {
  mockSections(true);
  const screen = await render(<SectionsDrawer test={test} user={user} onClose={vi.fn()} />);
  await screen.getByRole('button', { name: 'Move Hold down' }).click();
  await screen.getByRole('button', { name: 'Save order' }).click();
  await expect.element(screen.getByText('The section list has changed.')).toBeVisible();
  await expect.element(screen.getByText('Position 0 · Samples [9, 18)')).toBeVisible();
  await screen.getByRole('button', { name: 'Reload sections' }).click();
  await expect.element(screen.getByText('Position 0 · Samples [0, 9)')).toBeVisible();
  await expect.element(screen.getByRole('button', { name: 'Save order' })).not.toBeInTheDocument();
});

it('asks before closing the drawer with an unsaved order', async () => {
  mockSections();
  const onClose = vi.fn();
  const screen = await render(<SectionsDrawer test={test} user={user} onClose={onClose} />);
  await screen.getByRole('button', { name: 'Move Hold down' }).click();
  await screen.getByRole('button', { name: 'Close', exact: true }).click();
  expect(onClose).not.toHaveBeenCalled();
  await screen.getByRole('button', { name: 'Keep editing' }).click();
  await expect.element(screen.getByText('Position 0 · Samples [9, 18)')).toBeVisible();
  await screen.getByRole('button', { name: 'Close', exact: true }).click();
  await screen.getByRole('button', { name: 'Discard and close' }).click();
  expect(onClose).toHaveBeenCalledTimes(1);
});

it('blocks stale reorder saves until a conflict reload succeeds', async () => {
  const fetchMock = mockSections(true);
  const screen = await render(<SectionsDrawer test={test} user={user} onClose={vi.fn()} />);
  await screen.getByRole('button', { name: 'Move Hold down' }).click();
  await screen.getByRole('button', { name: 'Save order' }).click();
  await expect.element(screen.getByText('The section list has changed.')).toBeVisible();
  const save = screen.getByRole('button', { name: /Save order$/ });
  const reload = screen.getByRole('button', { name: 'Reload sections' });
  await expect.element(save).toBeDisabled();
  fetchMock.mockResolvedValueOnce(Response.json({ detail: 'Reload failed.' }, { status: 503 }));
  await reload.click();
  await expect.element(screen.getByText('Reload failed.')).toBeVisible();
  await expect.element(screen.getByText('Position 0 · Samples [9, 18)')).toBeVisible();
  await expect.element(save).toBeDisabled();
  await screen.getByRole('button', { name: 'Cancel changes' }).click();
  const move = screen.getByRole('button', { name: 'Move Hold down' });
  await expect.element(move).toBeDisabled();
  await expect.element(reload).toBeVisible();
  await reload.click();
  await expect.element(move).toBeEnabled();
  await expect.element(reload).not.toBeInTheDocument();
  expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'PATCH')).toHaveLength(1);
});

it('keeps metadata on one line and moves row actions below it on a narrow screen', async () => {
  const fetchMock = mockSections();
  fetchMock.mockResolvedValueOnce(Response.json([{ ...rows[0], start_sample: 2048, end_sample: 4096 }, rows[1]]));
  const screen = await render(<SectionsDrawer test={test} user={user} onClose={vi.fn()} />);
  const samples = screen.getByText('Position 0 · Samples [2048, 4096)', { exact: true });
  await expect.element(samples).toBeVisible();
  for (const width of [820, 390]) {
    await page.viewport(width, 720);
    await expect.poll(() => {
      const range = document.createRange();
      range.selectNodeContents(samples.element());
      const content = range.getClientRects();
      const edit = screen.getByRole('button', { name: 'Edit section' }).first().element().getBoundingClientRect();
      return {
        lines: content.length,
        fits: content[0]?.right <= width,
        actionsBelow: edit.top >= content[0]?.bottom,
      };
    }).toEqual({ lines: 1, fits: true, actionsBelow: width === 390 });
  }
});

it.each([
  { problem: 'non-finite', samples: [1, null, 3] },
  { problem: 'truncated', samples: [1, 2] },
])('rejects $problem signal samples and clears the preview error when switching tests', async ({ samples }) => {
  const other = { ...test, id: 'test-2', name: 'Flow' };
  const previewUser = { ...user, permissions: [...user.permissions,
    'devices.view_testrun', 'devices.view_signaltrace', 'devices.view_signaldefinition'] };
  const fetchMock = vi.fn(async (url: string) => {
    const { pathname, searchParams } = new URL(url, window.location.origin);
    if (pathname === '/backend/api/test-sections/reorder/') return Response.json([]);
    if (pathname === '/backend/api/test-runs/') {
      const results = searchParams.get('test') === test.id ? [{ id: 'run-1', sample_rate_hz: 100 }] : [];
      return Response.json({ count: results.length, next: null, previous: null, results });
    }
    if (pathname === '/backend/api/test-runs/run-1/signals/') {
      return Response.json([{ id: 'sig-1', name: 'Pressure', sample_count: 3 }]);
    }
    if (pathname === '/backend/api/test-runs/run-1/signals/sig-1/') {
      return Response.json({ id: 'sig-1', name: 'Pressure', samples });
    }
    return Response.json({ detail: 'Unexpected test request.' }, { status: 404 });
  });
  vi.stubGlobal('fetch', fetchMock);
  const onClose = vi.fn();
  const screen = await render(<SectionsDrawer key={test.id} test={test} user={previewUser} onClose={onClose} />);
  const error = screen.getByText('Incomplete or invalid samples for Pressure.', { exact: true });
  await expect.element(error).toBeVisible();
  await screen.rerender(<SectionsDrawer key={other.id} test={other} user={previewUser} onClose={onClose} />);
  await expect.element(screen.getByText('The latest recorded test has no signals to preview.')).toBeVisible();
  await expect.element(error).not.toBeInTheDocument();
});
