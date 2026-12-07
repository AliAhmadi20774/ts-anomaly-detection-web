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
  architecture_params: { hidden_size: number; num_layers: number; dropout: number };
  input_spec: { features: string[]; sample_rate_hz: number };
  preprocessing: { schema_version: 1; steps: PreprocessingStep[] };
}

export interface ManagedModelVersion {
  id: string;
  algorithm_key: string;
  algorithm_name: string;
  version: number;
  input_spec: { features: string[]; sample_rate_hz?: number };
  architecture_params: Record<string, unknown>;
  preprocessing: ModelVersionInput['preprocessing'] | null;
  status: 'awaiting_weights' | 'needs_validation' | 'ready' | 'unsupported';
}

export const managedModels = {
  list: (page?: number, page_size?: number) =>
    apiRequest<Page<ManagedModelVersion>>('/managed-models/', { params: { page, page_size } }),
  create: (data: ModelVersionInput) => apiRequest<ManagedModelVersion>('/managed-models/', { method: 'POST', data }),
  validateWeights: (id: string) =>
    apiRequest<ManagedModelVersion>(`/managed-models/${id}/validate-weights/`, { method: 'POST' }),
  upload: (id: string, file: File, folder?: string) => {
    const data = new FormData();
    data.append('file', file);
    if (folder?.trim()) data.append('device_folder', folder.trim());
    return apiRequest<ManagedModelVersion>(`/managed-models/${id}/weights/`, { method: 'POST', data });
  },
};
