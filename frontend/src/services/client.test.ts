import { afterEach, describe, expect, it, vi } from 'vitest';
import { apiRequest } from './client';

afterEach(() => {
  vi.unstubAllGlobals();
  document.cookie = 'csrftoken=; Max-Age=0; path=/';
});

describe('API request bodies', () => {
  it('lets the browser set the multipart boundary and includes the CSRF cookie', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response(JSON.stringify({ ok: true }), { status: 200 }));
    vi.stubGlobal('fetch', fetch);
    document.cookie = 'csrftoken=csrf-value; path=/';
    const data = new FormData();
    data.append('files', new Blob(['sample']), 'sample.dat');
    await apiRequest('/dat/preview/', { method: 'POST', data });
    const options = fetch.mock.calls[0][1];
    expect(options.body).toBe(data);
    expect(options.headers['Content-Type']).toBeUndefined();
    expect(options.headers['X-CSRFToken']).toBe('csrf-value');
    expect(options.credentials).toBe('same-origin');
  });

  it('keeps existing JSON requests unchanged', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response('{}', { status: 200 }));
    vi.stubGlobal('fetch', fetch);
    document.cookie = 'csrftoken=; Max-Age=0; path=/';
    await apiRequest('/device-types/', { method: 'POST', data: { name: 'Motor' } });
    expect(fetch.mock.calls[0][1].headers['Content-Type']).toBe('application/json');
    expect(fetch.mock.calls[0][1].body).toBe('{"name":"Motor"}');
  });

  it('downloads PDF bytes without JSON decoding or browser caching', async () => {
    const fetch = vi.fn().mockResolvedValue(new Response('%PDF-1.7\ncontent', {
      status: 200, headers: { 'Content-Type': 'application/pdf' },
    }));
    vi.stubGlobal('fetch', fetch);
    const pdf = await apiRequest<Blob>('/batch-analysis-runs/job/pdf/', {
      params: { device_run: 'serial' }, responseType: 'blob',
    });
    expect(await pdf.text()).toBe('%PDF-1.7\ncontent');
    expect(fetch.mock.calls[0][0]).toBe('/backend/api/batch-analysis-runs/job/pdf/?device_run=serial');
    expect(fetch.mock.calls[0][1]).toMatchObject({ cache: 'no-store', credentials: 'same-origin',
      headers: { Accept: 'application/pdf, application/json' } });
  });

  it('still reports JSON errors for a failed PDF request', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: 'Report unavailable.' }), { status: 404 })));
    await expect(apiRequest('/batch-analysis-runs/job/pdf/', { responseType: 'blob' }))
      .rejects.toThrow('Report unavailable.');
  });
});
