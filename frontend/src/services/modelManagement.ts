import { apiRequest } from './client';
import type { Page } from './definitions';

export type PreprocessingStep =
  | { type: 'resample'; method: 'mean' | 'min' | 'max' }
  | { type: 'window'; size: number; tail: 'drop' | 'reject' }
  | { type: 'normalize'; method: 'none' }
  | { type: 'normalize'; method: 'standardize'; mean: number[]; scale: number[] }
  | { type: 'normalize'; method: 'minmax'; scale: number[]; offset: number[]; range: number[]; clip: boolean };

export interface ModelVersionInput {
  version: number;
  display_name?: string;
  trained_for_id?: string;
  architecture_params: { hidden_size: number; num_layers: number; dropout: number };
  input_spec: { features: string[]; sample_rate_hz: number };
  preprocessing: { schema_version: 1; steps: PreprocessingStep[] };
}

export interface ManagedModelVersion {
  id: string;
  algorithm_key: string;
  algorithm_name: string;
  version: number;
  display_name: string;
  trained_for: SectionPath | null;
  used_in_count: number | null;
  input_spec: { features: string[]; sample_rate_hz?: number };
  architecture_params: Record<string, unknown>;
  preprocessing: ModelVersionInput['preprocessing'] | null;
  status: 'awaiting_weights' | 'needs_validation' | 'ready' | 'unsupported';
}

export interface SectionPath {
  id: string;
  name: string;
  test_id: string;
  test_name: string;
  device_type_id: string;
  device_type_name: string;
}

export interface ModelCatalogFilters {
  search?: string;
  device_type?: string;
  test?: string;
  section?: string;
  status?: ManagedModelVersion['status'];
  usage?: 'assigned' | 'unassigned';
  algorithm?: string;
  sample_rate_hz?: number;
}

export type ManagedModelDetail = ManagedModelVersion & { used_in: SectionPath[] | null };

export const managedModels = {
  list: (page?: number, page_size?: number, filters?: ModelCatalogFilters) =>
    apiRequest<Page<ManagedModelVersion>>('/managed-models/', { params: { page, page_size, ...filters } }),
  detail: (id: string, signal?: AbortSignal) =>
    apiRequest<ManagedModelDetail>(`/managed-models/${id}/`, { signal }),
  algorithms: (signal?: AbortSignal) =>
    apiRequest<{ key: string; name: string }[]>('/managed-models/algorithms/', { signal }),
  updateMetadata: (id: string, data: { display_name: string; trained_for_id?: string | null }) =>
    apiRequest<ManagedModelDetail>(`/managed-models/${id}/metadata/`, { method: 'PATCH', data }),
  create: (data: ModelVersionInput) => apiRequest<ManagedModelVersion>('/managed-models/', { method: 'POST', data }),
  validateWeights: (id: string) =>
    apiRequest<ManagedModelVersion>(`/managed-models/${id}/validate-weights/`, { method: 'POST' }),
  upload: (id: string, file: File) => {
    const data = new FormData();
    data.append('file', file);
    return apiRequest<ManagedModelVersion>(`/managed-models/${id}/weights/`, { method: 'POST', data });
  },
};
