import { apiRequest } from './client';
import type { Page } from './definitions';

export type WindowDecision = 'normal' | 'anomaly';
export type WindowSeverity = WindowDecision | 'warning' | 'critical';

export interface AnalysisDetail {
  id: string;
  test_run: string;
  config: string;
  config_name: string;
  section_name: string;
  status: 'running' | 'succeeded' | 'failed';
  started_at: string;
  finished_at: string | null;
  threshold: number;
  critical_threshold: number | null;
  source_sample_rate_hz: number;
  window_count: number;
  anomaly_count: number;
  error_message: string;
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
  severity: WindowSeverity;
}

export const analyses = {
  detail: (id: string, signal?: AbortSignal) => apiRequest<AnalysisDetail>(`/analysis-runs/${id}/`, { signal }),
  windows: (id: string, page: number, status?: WindowDecision, signal?: AbortSignal) =>
    apiRequest<Page<WindowResult>>(`/analysis-runs/${id}/windows/`, { params: { page, page_size: 20, status }, signal }),
};
