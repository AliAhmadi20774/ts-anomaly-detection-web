import { useCallback, useMemo } from 'react';
import { type SignalTraceData, type TestRunDetail, testRuns } from '@/services/testRuns';

export default function useTestData(deviceId: string | undefined, canView: boolean) {
  const cache = useMemo(() => ({
    details: new Map<string, Promise<TestRunDetail>>(),
    signals: new Map<string, Promise<SignalTraceData[]>>(),
  }), [deviceId, canView]);

  const getDetail = useCallback((id: string): Promise<TestRunDetail> => {
    if (!canView) return Promise.reject(new Error('Test result access is unavailable for your account.'));
    const stored = cache.details.get(id);
    if (stored) return stored;
    const request = testRuns.detail(id).catch((error) => {
      cache.details.delete(id);
      throw error;
    });
    cache.details.set(id, request);
    return request;
  }, [cache, canView]);

  const getSignals = useCallback((id: string, signalIds?: string[]): Promise<SignalTraceData[]> => {
    if (!canView) return Promise.reject(new Error('Signal access is unavailable for your account.'));
    const cacheKey = JSON.stringify([id, signalIds ? [...new Set(signalIds)].sort() : null]);
    const stored = cache.signals.get(cacheKey);
    if (stored) return stored;
    const request = (async () => {
      const summaries = await testRuns.signals(id);
      const requested = signalIds ? new Set(signalIds) : undefined;
      const selected = requested ? summaries.filter((summary) => requested.has(summary.id)) : summaries;
      if (requested && selected.length !== requested.size) {
        throw new Error('One or more analyzed signals are unavailable. Please try again.');
      }
      const signals: SignalTraceData[] = [];
      // Limit concurrent large sample downloads, keeping the API's signal order.
      for (let index = 0; index < selected.length; index += 4) {
        signals.push(...await Promise.all(selected.slice(index, index + 4).map(async (summary) => {
          const trace = await testRuns.signalSamples(id, summary.id);
          if (trace.samples.length !== summary.sample_count || !trace.samples.every(Number.isFinite)) {
            throw new Error(`Incomplete or invalid samples for ${summary.name}. Please try again.`);
          }
          return trace;
        })));
      }
      return signals;
    })().catch((error) => {
      cache.signals.delete(cacheKey);
      throw error;
    });
    cache.signals.set(cacheKey, request);
    return request;
  }, [cache, canView]);

  return { getDetail, getSignals };
}
