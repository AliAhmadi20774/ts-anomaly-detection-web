const backendProxy = {
  '/backend/': {
    target: process.env.BACKEND_URL || 'http://127.0.0.1:8000',
    // Preserve the browser host so Django can validate same-origin CSRF requests.
    changeOrigin: false,
    pathRewrite: { '^/backend': '' },
    // Match nginx.release.conf (120s) for DAT preview/import, PDF/report generation, and large signals.
    proxyTimeout: 120_000,
    timeout: 120_000,
  },
};

export default {
  dev: backendProxy,
  test: backendProxy,
  pre: backendProxy,
};
