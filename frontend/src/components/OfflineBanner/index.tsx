import { getIntl } from '@umijs/max';
import { Alert } from 'antd';
import { useEffect, useState, useSyncExternalStore } from 'react';
import { getBackendHealth } from '@/services/backendHealth';

const subscribeOnlineStatus = (callback: () => void) => {
  window.addEventListener('online', callback);
  window.addEventListener('offline', callback);
  return () => {
    window.removeEventListener('online', callback);
    window.removeEventListener('offline', callback);
  };
};

const getOnlineStatus = () =>
  typeof navigator === 'undefined' ? true : navigator.onLine;

const OfflineBanner: React.FC = () => {
  const isOnline = useSyncExternalStore(
    subscribeOnlineStatus,
    getOnlineStatus,
    () => true,
  );

  const [serverUnavailable, setServerUnavailable] = useState(false);

  useEffect(() => {
    if (!isOnline) return;
    const controller = new AbortController();
    let timer: ReturnType<typeof setTimeout>;

    const checkConnection = async () => {
      try {
        await getBackendHealth(controller.signal);
        if (!controller.signal.aborted) setServerUnavailable(false);
      } catch {
        if (!controller.signal.aborted) setServerUnavailable(true);
      } finally {
        if (!controller.signal.aborted) timer = setTimeout(checkConnection, 30_000);
      }
    };

    void checkConnection();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [isOnline]);

  if (isOnline && !serverUnavailable) return null;

  const intl = getIntl();

  return (
    <Alert
      type="warning"
      showIcon
      closable={false}
      style={{
        position: 'fixed',
        top: 8,
        left: '50%',
        transform: 'translateX(-50%)',
        zIndex: 10,
        maxWidth: 480,
      }}
      title={isOnline
        ? intl.formatMessage({ id: 'app.network.serverUnavailable', defaultMessage: 'Can’t connect to the server.' })
        : intl.formatMessage({ id: 'app.network.offline', defaultMessage: 'You are currently offline. Some features may be unavailable.' })}
    />
  );
};

export default OfflineBanner;
