import { apiRequest } from './client';
import type { Page } from './definitions';

export interface FlatResultData {
  columns: string[];
  column_count: number;
  flattened_rows: string[];
}

export interface TestRunDetail {
  id: string;
  flat_result_data: FlatResultData | null;
  source_operator_name: string;
  sample_rate_hz: number | null;
}

export interface SignalTraceSummary {
  id: string;
  name: string;
  sample_count: number;
}

export interface SignalTraceData {
  id: string;
  name: string;
  samples: number[];
}

interface TestRunReference {
  id: string;
  device_serial_number: string;
  sample_rate_hz: number;
}

export const testRuns = {
  list: (test: string, signal?: AbortSignal) =>
    apiRequest<Page<TestRunReference>>('/test-runs/', { params: { test, page_size: 1 }, signal }),
  detail: (id: string, signal?: AbortSignal) => apiRequest<TestRunDetail>(`/test-runs/${id}/`, { signal }),
  signals: (id: string, signal?: AbortSignal) => apiRequest<SignalTraceSummary[]>(`/test-runs/${id}/signals/`, { signal }),
  signalSamples: (runId: string, signalId: string, signal?: AbortSignal) =>
    apiRequest<SignalTraceData>(`/test-runs/${runId}/signals/${signalId}/`, { signal }),
};
