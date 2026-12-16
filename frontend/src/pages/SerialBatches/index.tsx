import type { ProColumns } from '@ant-design/pro-components';
import { PageContainer, ProTable } from '@ant-design/pro-components';
import { Link, useModel } from '@umijs/max';
import { Alert } from 'antd';
import { useEffect, useState } from 'react';
import { FilterSearch, FilterSelect, ListFilters, listPagination, listTableDefaults } from '@/components/ListFilters';
import { hasPermission } from '@/services/auth';
import type { DeviceType } from '@/services/definitions';
import { type MeasurementBatch, measurementBatches } from '@/services/measurementBatches';
import { listAll } from '@/services/sectionConfiguration';
import { formatTehranDateTime } from '@/utils/dateTime';

export default function SerialBatchesPage() {
  const [loadError, setLoadError] = useState<string>();
  const [deviceError, setDeviceError] = useState<string>();
  const [devices, setDevices] = useState<DeviceType[]>([]);
  const [deviceType, setDeviceType] = useState<string>();
  const [serialSearch, setSerialSearch] = useState('');
  const { initialState } = useModel('@@initialState');
  const canViewDevices = hasPermission(initialState?.currentUser, 'devices.view_devicetype');

  useEffect(() => {
    if (!canViewDevices) return;

    const controller = new AbortController();
    listAll<DeviceType>('/device-types/', {}, controller.signal)
      .then((items) => {
        if (!controller.signal.aborted) setDevices(items);
      })
      .catch(() => {
        if (!controller.signal.aborted) setDeviceError('Could not load device types.');
      });
    return () => controller.abort();
  }, [canViewDevices]);

  const columns: ProColumns<MeasurementBatch>[] = [
    { title: 'Received at', dataIndex: 'created_at', search: false,
      render: (_, batch) => <Link to={`/serial-batches/${batch.id}`}>{formatTehranDateTime(batch.created_at)}</Link> },
    {
      title: 'Device type', key: 'device_type', search: false,
      render: (_, batch) => [...new Set(batch.devices.map((device) => device.device_type_name))].join(', ') || '—',
    },
    { title: 'Serials', key: 'serials', search: false, render: (_, batch) => batch.devices.length },
    { title: 'Recorded by', dataIndex: 'recorded_by_code', search: false },
  ];

  return (
    <PageContainer title="Serial batches" subTitle="Select a batch to browse its serial numbers and tests.">
      {deviceError && <Alert type="error" showIcon title={deviceError} style={{ marginBottom: 16 }} />}
      {loadError && <Alert type="error" showIcon title={loadError} style={{ marginBottom: 16 }} />}
      <ProTable<MeasurementBatch>
        {...listTableDefaults}
        rowKey="id"
        columns={columns}
        params={{ device_type: deviceType, search: serialSearch.trim() || undefined }}
        pagination={listPagination}
        headerTitle={(
          <ListFilters>
            <FilterSearch label="Search serial number" value={serialSearch} onChange={setSerialSearch} />
            {canViewDevices && (
              <FilterSelect
                aria-label="Device type"
                placeholder="All device types"
                value={deviceType}
                options={devices.map((device) => ({ value: device.id, label: device.name }))}
                onChange={setDeviceType}
              />
            )}
          </ListFilters>
        )}
        request={async (params) => {
          setLoadError(undefined);
          const result = await measurementBatches.list({ page: params.current, page_size: params.pageSize,
            device_type: params.device_type, search: params.search || undefined });
          return { data: result.results, success: true, total: result.count };
        }}
        onRequestError={(error) => setLoadError(error.message)}
      />
    </PageContainer>
  );
}
