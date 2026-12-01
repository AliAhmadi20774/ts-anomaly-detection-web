import { useEffect, useState } from 'react';

function readOpened(key: string): Set<string> {
  try {
    const value: unknown = JSON.parse(localStorage.getItem(key) ?? '[]');
    return new Set(Array.isArray(value) ? value.filter((id): id is string => typeof id === 'string') : []);
  } catch {
    return new Set();
  }
}

/** Browser-local opening history, isolated by user and saved analysis job. */
export default function useOpenedImages(userId: number | undefined, jobId: string) {
  const key = `anomaly-images-opened:${userId ?? 'anonymous'}:${jobId}`;
  const [state, setState] = useState(() => ({ key, ids: readOpened(key) }));
  const opened = state.key === key ? state.ids : readOpened(key);

  useEffect(() => {
    setState({ key, ids: readOpened(key) });
    const sync = (event: StorageEvent) => {
      if (event.key === key || event.key === null) setState({ key, ids: readOpened(key) });
    };
    window.addEventListener('storage', sync);
    return () => window.removeEventListener('storage', sync);
  }, [key]);

  const markOpened = (id: string) => {
    const ids = new Set([...opened, ...readOpened(key), id]);
    setState({ key, ids });
    try {
      localStorage.setItem(key, JSON.stringify([...ids]));
    } catch {
      // Opening images still works when browser storage is unavailable.
    }
  };
  return { opened, markOpened };
}
