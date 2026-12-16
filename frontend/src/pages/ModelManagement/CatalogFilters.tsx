import { Alert, Button, InputNumber, Space } from 'antd';
import { useEffect, useState } from 'react';
import { FilterSearch, FilterSelect, ListFilters } from '@/components/ListFilters';
import type { DeviceType, TestDefinition } from '@/services/definitions';
import { managedModels, type ModelCatalogFilters, type SectionPath } from '@/services/modelManagement';
import { listAll, sections } from '@/services/sectionConfiguration';

export const statusLabels = {
  awaiting_weights: { label: 'Awaiting weights', color: 'default' },
  needs_validation: { label: 'Needs validation', color: 'warning' },
  ready: { label: 'Ready', color: 'success' },
  unsupported: { label: 'Unsupported algorithm', color: 'default' },
};

export type SectionScope = Pick<ModelCatalogFilters, 'device_type' | 'test' | 'section'>;

export function formatSectionPath(section: SectionPath) {
  return [section.device_type_name, section.test_name, section.name].join(' / ');
}

export function SectionScopeFields({ value, onChange, initial, forFilter = false }: {
  value: SectionScope;
  onChange: (value: SectionScope) => void;
  initial?: SectionPath | null;
  forFilter?: boolean;
}) {
  const [devices, setDevices] = useState<DeviceType[]>([]);
  const [tests, setTests] = useState<DeviceType[]>([]);
  const [testSections, setTestSections] = useState<DeviceType[]>([]);
  const [error, setError] = useState<string>();

  useEffect(() => {
    const controller = new AbortController();
    listAll<DeviceType>('/device-types/', {}, controller.signal).then(setDevices).catch(() => {
      if (!controller.signal.aborted) setError('Could not load device types.');
    });
    return () => controller.abort();
  }, []);
  useEffect(() => {
    setTests([]);
    if (!value.device_type) return;
    const controller = new AbortController();
    listAll<TestDefinition>('/test-definitions/', { device_type: value.device_type }, controller.signal)
      .then(setTests).catch(() => {
        if (!controller.signal.aborted) setError('Could not load tests.');
      });
    return () => controller.abort();
  }, [value.device_type]);
  useEffect(() => {
    setTestSections([]);
    if (!value.test) return;
    const controller = new AbortController();
    sections.list(value.test, controller.signal).then(setTestSections).catch(() => {
      if (!controller.signal.aborted) setError('Could not load sections.');
    });
    return () => controller.abort();
  }, [value.test]);

  const options = (rows: DeviceType[], id?: string, label?: string) => [
    ...rows.map((row) => ({ value: row.id, label: row.name })),
    ...(id && label && !rows.some((row) => row.id === id) ? [{ value: id, label }] : []),
  ];
  return <>
    {error && <Alert type="error" title={error} showIcon closable onClose={() => setError(undefined)} />}
    <ListFilters>
      <FilterSelect aria-label="Device type" placeholder={forFilter ? 'All device types' : 'Device type'} value={value.device_type}
        options={options(devices, value.device_type, value.device_type === initial?.device_type_id ? initial?.device_type_name : undefined)}
        onChange={(device_type: string | undefined) => { setError(undefined); onChange({ device_type }); }} />
      <FilterSelect aria-label="Test" placeholder={forFilter ? (value.device_type ? 'All tests' : 'Select a device first') : 'Test'}
        disabled={!value.device_type} value={value.test}
        options={options(tests, value.test, value.test === initial?.test_id ? initial?.test_name : undefined)}
        onChange={(test: string | undefined) => { setError(undefined); onChange({ device_type: value.device_type, test }); }} />
      <FilterSelect aria-label="Section" placeholder={forFilter ? (value.test ? 'All sections' : 'Select a test first') : 'Section'}
        disabled={!value.test} value={value.section}
        options={options(testSections, value.section, value.section === initial?.id ? initial?.name : undefined)}
        onChange={(section: string | undefined) => onChange({ ...value, section })} />
    </ListFilters>
  </>;
}

export function CatalogFilters({ value, onChange, canViewUsage }: {
  value: ModelCatalogFilters;
  onChange: (value: ModelCatalogFilters) => void;
  canViewUsage: boolean;
}) {
  const [showMore, setShowMore] = useState(false);
  const [algorithms, setAlgorithms] = useState<{ key: string; name: string }[]>([]);
  const [algorithmError, setAlgorithmError] = useState(false);
  useEffect(() => {
    if (!showMore) return;
    const controller = new AbortController();
    setAlgorithmError(false);
    managedModels.algorithms(controller.signal).then(setAlgorithms).catch(() => {
      if (!controller.signal.aborted) setAlgorithmError(true);
    });
    return () => controller.abort();
  }, [showMore]);

  const { device_type, test, section } = value;
  const hasScope = Boolean(device_type || test || section);
  return <Space orientation="vertical" style={{ width: '100%' }}>
    <ListFilters>
      <FilterSearch label="Search models" placeholder="Search name, version, or input" maxLength={160}
        value={value.search ?? ''} onChange={(search) => onChange({ ...value, search })} />
      {canViewUsage && <SectionScopeFields forFilter value={{ device_type, test, section }}
        onChange={(scope) => onChange({ ...value, device_type: scope.device_type, test: scope.test, section: scope.section,
          usage: scope.device_type && value.usage === 'unassigned' ? undefined : value.usage })} />}
      <FilterSelect<NonNullable<ModelCatalogFilters['status']>> aria-label="Model status" placeholder="All statuses" value={value.status}
        options={Object.entries(statusLabels).map(([key, item]) => ({ value: key, label: item.label }))}
        onChange={(status: ModelCatalogFilters['status']) => onChange({ ...value, status })} />
      {canViewUsage && <FilterSelect<NonNullable<ModelCatalogFilters['usage']>> aria-label="Model usage" placeholder="Any usage" value={value.usage}
        options={[{ value: 'assigned', label: 'Used in sections' }, { value: 'unassigned', label: 'Not assigned', disabled: hasScope }]}
        onChange={(usage: ModelCatalogFilters['usage']) => onChange({ ...value, usage })} />}
      <Button aria-expanded={showMore} onClick={() => setShowMore(!showMore)}>
        {showMore ? 'Fewer filters' : 'More filters'}{value.algorithm || value.sample_rate_hz ? ' (active)' : ''}
      </Button>
    </ListFilters>
    {showMore && <ListFilters>
      <FilterSelect aria-label="Algorithm" placeholder="All algorithms" value={value.algorithm}
        options={algorithms.map(({ key, name }) => ({ value: key, label: name }))}
        onChange={(algorithm: string | undefined) => onChange({ ...value, algorithm })} />
      <InputNumber aria-label="Model input rate in Hz" placeholder="Model input rate (Hz)" style={{ width: 190, maxWidth: '100%' }}
        min={0} value={value.sample_rate_hz ?? null}
        onChange={(rate) => onChange({ ...value, sample_rate_hz: rate != null && rate > 0 ? rate : undefined })} />
      {algorithmError && <Alert type="error" title="Could not load algorithms." showIcon />}
    </ListFilters>}
  </Space>;
}
