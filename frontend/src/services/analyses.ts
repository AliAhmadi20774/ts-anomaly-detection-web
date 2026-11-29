import { apiRequest } from './client';
import type { Page } from './definitions';

export interface AnalysisConfig {
  id: string;
  name: string;
  section_name: string;
  algorithm_name: string;
  model_version_number: number;
  signal_names: string[];
}

export type AnalysisStatus = 'running' | 'succeeded' | 'failed';
export type WindowDecision = 'normal' | 'anomaly';

export interface AnalysisRun {
  id: string;
  test_run: string;
  config: string;
  config_name: string;
  section_name: string;
  status: AnalysisStatus;
  started_at: string;
  finished_at: string | null;
  threshold: number;
  source_sample_rate_hz: number;
  window_count: number;
  anomaly_count: number;
  error_message: string;
}

export interface AnalysisDetail extends AnalysisRun {
  settings_snapshot: {
    model: { algorithm_key: string; version: number };
    inputs: { feature_name: string; signal_name: string }[];
  };
}

export interface WindowResult {
  id: number;
  start_sample: number;
  end_sample: number;
  start_time_s: number;
  end_time_s: number;
  score: number;
  status: WindowDecision;
}

export const analyses = {
  configs: (test: string, page = 1, signal?: AbortSignal) =>
    apiRequest<Page<AnalysisConfig>>('/section-model-configs/', { params: { test, page, page_size: 100 }, signal }),
  history: (test_run: string, page = 1, signal?: AbortSignal) =>
    apiRequest<Page<AnalysisRun>>('/analysis-runs/', { params: { test_run, page, page_size: 50 }, signal }),
  detail: (id: string, signal?: AbortSignal) => apiRequest<AnalysisDetail>(`/analysis-runs/${id}/`, { signal }),
  windows: (id: string, page: number, status?: WindowDecision, signal?: AbortSignal) =>
    apiRequest<Page<WindowResult>>(`/analysis-runs/${id}/windows/`, { params: { page, page_size: 20, status }, signal }),
  run: (test_run: string, config: string) =>
    apiRequest<AnalysisRun>('/analysis-runs/', { method: 'POST', data: { test_run, config } }),
};
