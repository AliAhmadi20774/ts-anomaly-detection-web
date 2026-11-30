import { defineConfig } from '@umijs/max';
import defaultSettings from './defaultSettings';
import proxy from './proxy';
import routes from './routes';

const { UMI_ENV = 'dev' } = process.env;

export default defineConfig({
  hash: true,
  publicPath: '/',
  routes,
  ignoreMomentLocale: true,
  proxy: proxy[UMI_ENV as keyof typeof proxy],
  fastRefresh: true,
  model: {},
  initialState: {},
  title: 'Anomaly Detection',
  layout: { locale: true, ...defaultSettings },
  moment2dayjs: { preset: 'antd' },
  locale: { default: 'en-US', antd: true, baseNavigator: false },
  antd: {
    appConfig: {},
    configProvider: {
      variant: 'filled',
      theme: {
        token: {
          fontFamily: '-apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif',
        },
      },
    },
  },
  request: {},
  reactQuery: {},
  access: {},
  headScripts: [{ src: '/scripts/loading.js', async: true }],

  mock: false,
  // Keep eager loading in development to prevent lazy-chunk HMR reload loops.
  utoopack: {
    devServer: { dynamicHmrChunkLists: false, lazyDynamicImports: false },
  },
});
