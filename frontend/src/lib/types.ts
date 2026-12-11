/**
 * API shapes for /api/v1 (docs/phase-0/DESIGN.md §10). The backend is the
 * source of truth; these types only describe what the UI reads.
 */

export type BusinessUnitCode = 'STOCK_VIDEO' | 'CLIENT_SERVICES' | 'KOPI_RETAIL';

export const TASK_STATUSES = [
  'DRAFT',
  'QUEUED',
  'ASSIGNED',
  'IN_PROGRESS',
  'WAITING_APPROVAL',
  'BLOCKED',
  'COMPLETED',
  'FAILED',
  'CANCELLED',
] as const;

export type TaskStatus = (typeof TASK_STATUSES)[number];

export type ScopeType = 'GLOBAL' | 'BUSINESS_UNIT';

export interface FieldError {
  field: string;
  code: string;
}

export interface ErrorResponse {
  code: string;
  message: string;
  request_id: string;
  field_errors?: FieldError[];
}

export interface RoleGrant {
  grant_id: string;
  role: string;
  role_name: string;
  scope_type: ScopeType;
  business_unit_id: string | null;
}

export interface MeBusinessUnit {
  id: string;
  code: BusinessUnitCode | string;
  name: string;
  permissions: string[];
}

export interface Me {
  user: {
    id: string;
    email: string;
    display_name: string;
    status: string;
  };
  session: {
    id: string;
    mfa_authenticated: boolean;
    auth_time: string;
    expires_at: string;
    idle_expires_at: string;
  };
  csrf_token: string;
  roles: RoleGrant[];
  global_permissions: string[];
  business_units: MeBusinessUnit[];
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export type TaskCounts = Partial<Record<TaskStatus, number>>;

export interface OfficeOverviewUnit {
  id: string;
  code: BusinessUnitCode | string;
  name: string;
  task_counts: TaskCounts;
  open_task_count: number;
}

export interface OfficeOverview {
  generated_at: string;
  business_units: OfficeOverviewUnit[];
  totals: {
    task_counts: TaskCounts;
    open_task_count: number;
  };
  agents: {
    enabled: boolean;
    phase: number;
  };
}

export interface Task {
  id: string;
  business_unit_id: string;
  title: string;
  description: string | null;
  task_type: string;
  status: TaskStatus;
  priority: number;
  requested_by: { id: string; display_name: string };
  due_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface SessionInfo {
  id: string;
  created_at: string;
  last_seen_at: string;
  expires_at: string;
  mfa_authenticated: boolean;
  ip_address: string | null;
  user_agent: string | null;
  current: boolean;
}

export interface RoleDefinition {
  code: string;
  name: string;
  description: string;
  requires_mfa: boolean;
  global_only: boolean;
  permissions: string[];
}

export type UserStatus = 'INVITED' | 'ACTIVE' | 'SUSPENDED';

export interface User {
  id: string;
  email: string;
  display_name: string;
  status: UserStatus;
  last_login_at: string | null;
  created_at: string;
  roles: RoleGrant[];
}

export type AuditOutcome = 'SUCCESS' | 'DENIED' | 'FAILED';

export interface AuditEntry {
  id: string;
  seq: number;
  occurred_at: string;
  actor_type: string;
  actor_user_id: string | null;
  business_unit_id: string | null;
  action: string;
  resource_type: string;
  resource_id: string | null;
  outcome: AuditOutcome;
  reason_code: string | null;
  request_id: string | null;
  metadata: Record<string, unknown>;
}
