import { apiRequest } from './client';
import type { Page } from './definitions';

export interface BatchTestChoice {
  id: string;
  name: string;
}

export interface BatchAnalysisJob {
  id: string;
  batch: string;
  all_tests: boolean;
  tests: BatchTestChoice[];
  status: 'queued' | 'running' | 'completed' | 'failed' | 'interrupted';
  created_at: string;
  total_count: number;
  completed_count: number;
  failed_count: number;
  skipped_count: number;
  generate_images: boolean;
  generate_normal_images: boolean;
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
  critical_threshold: number | null;
  window_count: number;
  anomaly_count: number;
  decision: 'anomaly' | 'normal' | 'unassessed';
  error_message: string;
}

export interface ReportSerial {
  id: string;
  serial_number: string;
  decision: 'anomaly' | 'normal' | 'unassessed';
  has_unassessed: boolean;
  test_count: number;
  evaluated_tests: number;
  images: { analysis_id: string; test_name: string; section_name: string; config_name: string }[];
  image_failures: number;
  images_requested: boolean;
  tests: { id: string; name: string; total_sections: number; anomalous_sections: number; sections_with_anomaly: string[]; status: string; evaluated: boolean }[];
}

export interface ReportSerials extends Page<ReportSerial> {
  summary: { total: number; anomaly: number; normal: number; unassessed: number };
  tests: { test_id: string; test_name: string }[];
}

export interface ReportSection {
  id: string;
  analysis_id: string | null;
  name: string;
  config_name: string;
  status: BatchAnalysisItem['status'];
  decision: ReportSerial['decision'];
  threshold: number | null;
  critical_threshold: number | null;
  start_time_s: number | null;
  end_time_s: number | null;
  model: { algorithm_key: string; version: number } | null;
  window_count: number;
  anomaly_count: number;
  max_score: number | null;
  anomaly_ranges: [number, number][];
  warning_ranges: [number, number][];
  critical_ranges: [number, number][] | null;
}

export interface ReportTest {
  test_id: string;
  test_run: string | null;
  test_name: string;
  sample_rate_hz: number | null;
  signals: { id: string; trace_id: string | null; name: string; sample_count: number; points: [number, number][]; error_message: string }[];
  sections: ReportSection[];
}

export interface SerialReport {
  device_run: string;
  serial_number: string;
  device_type_name: string;
  tests: ReportTest[];
}

type BatchImageOptions = Pick<BatchAnalysisJob, 'generate_images' | 'generate_normal_images'>;
export type BatchDecisionFilter = BatchAnalysisItem['decision'] | 'needs_review';
export type BatchReportSort = 'serial' | 'anomalous_sections' | 'severity';

export const defaultBatchImageOptions: BatchImageOptions = {
  generate_images: true,
  generate_normal_images: false,
};

export const batchTestLabel = (job: BatchAnalysisJob) => job.all_tests ? 'All tests' : job.tests.map((test) => test.name).join(', ');

export const batchAnalyses = {
  options: (batch: string, signal?: AbortSignal) =>
    apiRequest<{ tests: BatchTestChoice[] }>('/batch-analysis-runs/options/', { params: { batch }, signal }),
  history: (batch: string, page: number, signal?: AbortSignal) =>
    apiRequest<Page<BatchAnalysisJob>>('/batch-analysis-runs/', { params: { batch, page, page_size: 50 }, signal }),
  detail: (id: string, signal?: AbortSignal) => apiRequest<BatchAnalysisJob>(`/batch-analysis-runs/${id}/`, { signal }),
  items: (id: string, page: number, search: string, decision?: BatchDecisionFilter, signal?: AbortSignal) =>
    apiRequest<Page<BatchAnalysisItem>>(`/batch-analysis-runs/${id}/items/`, { params: { page, page_size: 20, search, decision }, signal }),
  serials: (id: string, search: string, decision?: BatchDecisionFilter, signal?: AbortSignal, test?: string, sort?: BatchReportSort) =>
    apiRequest<ReportSerials>(`/batch-analysis-runs/${id}/serials/`, { params: { all_rows: 'true', search, decision, test, sort }, signal }),
  report: (id: string, device_run: string, signal?: AbortSignal) =>
    apiRequest<SerialReport>(`/batch-analysis-runs/${id}/report/`, { params: { device_run }, signal }),
  imageUrl: (id: string, analysis: string) =>
    `/backend/api/batch-analysis-runs/${encodeURIComponent(id)}/image/?analysis=${encodeURIComponent(analysis)}`,
  pdf: (id: string, device_run: string, signal?: AbortSignal) =>
    apiRequest<Blob>(`/batch-analysis-runs/${id}/pdf/`, { params: { device_run }, responseType: 'blob', signal }),
  start: (batch: string, tests: string[] | null, images = defaultBatchImageOptions) =>
    apiRequest<BatchAnalysisJob>('/batch-analysis-runs/', {
      method: 'POST',
      data: { batch, tests, ...images },
    }),
};
