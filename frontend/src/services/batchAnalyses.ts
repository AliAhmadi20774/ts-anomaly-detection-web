import { apiRequest } from './client';
import type { Page } from './definitions';

export interface BatchAnalysisJob {
  id: string;
  batch: string;
  test: string | null;
  test_name: string;
  status: 'queued' | 'running' | 'completed' | 'failed' | 'interrupted';
  created_at: string;
  total_count: number;
  completed_count: number;
  failed_count: number;
  skipped_count: number;
}

export interface BatchAnalysisItem {
  id: string;
  device_run: string;
  serial_number: string;
  test_name: string;
  section_name: string;
  config_name: string;
  status: 'pending' | 'running' | 'succeeded' | 'failed' | 'missing_test' | 'unconfigured' | 'interrupted';
  analysis_id: string | null;
  threshold: number | null;
  window_count: number;
  anomaly_count: number;
  decision: 'anomaly' | 'normal' | 'unassessed';
  error_message: string;
}

export const batchAnalyses = {
  options: (batch: string, signal?: AbortSignal) =>
    apiRequest<{ tests: { id: string; name: string }[] }>('/batch-analysis-runs/options/', { params: { batch }, signal }),
  history: (batch: string, page: number, signal?: AbortSignal) =>
    apiRequest<Page<BatchAnalysisJob>>('/batch-analysis-runs/', { params: { batch, page, page_size: 50 }, signal }),
  detail: (id: string, signal?: AbortSignal) => apiRequest<BatchAnalysisJob>(`/batch-analysis-runs/${id}/`, { signal }),
  items: (id: string, page: number, search: string, decision?: string, signal?: AbortSignal) =>
    apiRequest<Page<BatchAnalysisItem>>(`/batch-analysis-runs/${id}/items/`, { params: { page, page_size: 20, search, decision }, signal }),
  start: (batch: string, test: string | null) =>
    apiRequest<BatchAnalysisJob>('/batch-analysis-runs/', { method: 'POST', data: { batch, test } }),
};
