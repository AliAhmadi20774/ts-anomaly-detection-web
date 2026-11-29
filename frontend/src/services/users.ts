import { apiRequest } from './client';
import type { Page } from './definitions';

export interface UserRecord {
  id: number;
  username: string;
  first_name: string;
  last_name: string;
  name: string;
  is_active: boolean;
  is_staff: boolean;
  is_superuser: boolean;
  last_login: string | null;
  date_joined: string;
}

export interface UserCreateInput {
  username: string;
  password: string;
  first_name?: string;
  last_name?: string;
  is_active?: boolean;
}

export type UserUpdateInput = Partial<UserCreateInput>;

export interface UserListParams {
  page?: number;
  page_size?: number;
  search?: string;
  is_active?: boolean;
}

function booleanParam(value: boolean | undefined): string | undefined {
  return value === undefined ? undefined : value ? 'true' : 'false';
}

export const users = {
  list: (params: UserListParams = {}) =>
    apiRequest<Page<UserRecord>>('/users/', {
      params: {
        page: params.page,
        page_size: params.page_size,
        search: params.search,
        is_active: booleanParam(params.is_active),
      },
    }),
  create: (data: UserCreateInput) =>
    apiRequest<UserRecord>('/users/', { method: 'POST', data }),
  update: (id: number, data: UserUpdateInput) =>
    apiRequest<UserRecord>(`/users/${id}/`, { method: 'PATCH', data }),
  remove: (id: number) =>
    apiRequest<void>(`/users/${id}/`, { method: 'DELETE' }),
};
