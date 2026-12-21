import { SearchOutlined } from '@ant-design/icons';
import type { ActionType } from '@ant-design/pro-components';
import { Flex, Input, Select, type SelectProps } from 'antd';
import type { ReactNode } from 'react';

export const listFilterDelay = 250;

export const listTableDefaults = {
  search: false as const,
  debounceTime: listFilterDelay,
  options: { density: false, fullScreen: false, setting: false },
};

export const listPagination = { defaultPageSize: 20, showSizeChanger: true, pageSizeOptions: [20, 50, 100] };

export function reloadAfterListDelete(action?: ActionType) {
  if (!action) return;
  const { current, pageSize, total } = action.pageInfo ?? {};
  if (current && current > 1 && pageSize && total === (current - 1) * pageSize + 1) {
    // ProTable fetches after a page change; reloading here would also request the empty page.
    action.setPageInfo?.({ current: current - 1 });
  } else {
    void action.reload();
  }
}

export function ListFilters({ children }: { children: ReactNode }) {
  return <Flex gap={8} wrap align="center" style={{ minWidth: 0, maxWidth: '100%' }}>{children}</Flex>;
}

export function FilterSearch({ label, placeholder = label, value, onChange, width = 220, maxLength }: {
  label: string;
  placeholder?: string;
  value: string;
  onChange: (value: string) => void;
  width?: number;
  maxLength?: number;
}) {
  return <Input aria-label={label} placeholder={placeholder} value={value} allowClear
    prefix={<SearchOutlined aria-hidden="true" />} style={{ width, maxWidth: '100%' }} maxLength={maxLength}
    onChange={(event) => onChange(event.target.value)} />;
}

export function FilterSelect<Value extends string = string>({ width = 190, ...props }: SelectProps<Value> & { width?: number }) {
  return <Select<Value> allowClear showSearch={{ optionFilterProp: 'label' }}
    style={{ width, maxWidth: '100%' }} {...props} />;
}
