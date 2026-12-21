import { apiRequest } from './client';
import type { Page, SignalDefinition } from './definitions';

export interface SectionFields {
  name: string;
  start_sample: number;
  end_sample: number;
}

export interface TestSection extends SectionFields {
  id: string;
  test: string;
  position: number;
  configuration_count: number;
}

export interface ModelOption {
  id: string;
  algorithm_key: string;
  algorithm_name: string;
  version: number;
  display_name?: string;
  features: string[];
}

export interface ConfigurationFields {
  name: string;
  model_version: string;
  threshold: number;
  critical_threshold: number;
  stride: number;
  batch_size: number;
  inference_params: { reconstruction_repeats: number };
  inputs: { feature_name: string; signal: string }[];
}

export interface SectionConfiguration extends ConfigurationFields {
  id: string;
  section: string;
  model_label: string;
  model_features: string[];
  inputs: { feature_name: string; signal: string; signal_name: string }[];
}

export async function listAll<T>(path: string, filters: Record<string, string>, signal?: AbortSignal) {
  const items: T[] = [];
  for (let page = 1; ; page += 1) {
    const result = await apiRequest<Page<T>>(path, {
      params: { ...filters, page, page_size: 100 }, signal,
    });
    items.push(...result.results);
    if (!result.next) return items;
  }
}

export const sections = {
  list: (test: string, signal?: AbortSignal) => listAll<TestSection>('/test-sections/', { test }, signal),
  orderSnapshot: (test: string, signal?: AbortSignal) =>
    apiRequest<TestSection[]>('/test-sections/reorder/', { params: { test }, signal }),
  reorder: (test: string, previous_order: string[], section_ids: string[]) =>
    apiRequest<TestSection[]>('/test-sections/reorder/', { method: 'PATCH', data: { test, previous_order, section_ids } }),
  save: (test: string, data: SectionFields, id?: string) => id
    ? apiRequest<TestSection>(`/test-sections/${id}/`, { method: 'PATCH', data })
    : apiRequest<TestSection>('/test-sections/', { method: 'POST', data: { ...data, test } }),
  remove: (id: string) => apiRequest<void>(`/test-sections/${id}/`, { method: 'DELETE' }),
};

export const configurations = {
  list: (section: string, signal?: AbortSignal) =>
    listAll<SectionConfiguration>('/section-configurations/', { section }, signal),
  save: (section: string, data: ConfigurationFields, id?: string) => id
    ? apiRequest<SectionConfiguration>(`/section-configurations/${id}/`, { method: 'PATCH', data })
    : apiRequest<SectionConfiguration>('/section-configurations/', { method: 'POST', data: { ...data, section } }),
  remove: (id: string) => apiRequest<void>(`/section-configurations/${id}/`, { method: 'DELETE' }),
};

export const modelOptions = (signal?: AbortSignal) => listAll<ModelOption>('/model-versions/', {}, signal);
export const signalOptions = (test: string, signal?: AbortSignal) =>
  listAll<SignalDefinition>('/signal-definitions/', { test }, signal);
