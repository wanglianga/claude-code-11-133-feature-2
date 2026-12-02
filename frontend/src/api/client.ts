/** 后端 API 客户端：token 管理、operation_id 注入、统一错误。 */

export const TOKEN_KEY = 'ftc_token_v1';
export const USER_KEY = 'ftc_user_v1';
export const ZONE_KEY = 'ftc_zone_v1';
export const VIEW_KEY = 'ftc_view_v1';

export interface UserInfo {
  id: number;
  username: string;
  display_name: string;
}

export interface CalendarInfo {
  id: number;
  owner_id: number;
  name: string;
  color: string;
  is_visible: boolean;
  created_at?: string | null;
}

export interface EventInfo {
  id: number;
  uid: string;
  calendar_id: number;
  title: string;
  description: string;
  created_zone_id: string;
  start_utc_min: number;
  end_utc_min: number;
  duration_min: number;
  revision: number;
  seed_key?: string | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface Candidate {
  utc_min: number;
  offset_min: number;
  segment_index: number;
  utc_label: string;
  local_label: string;
}

export interface OffsetTable {
  schema: string;
  epoch_utc: string;
  zones: Array<{
    id: string;
    name: string;
    description?: string;
    segments: Array<{ start_utc_min: number; end_utc_min: number; offset_min: number }>;
  }>;
}

export interface GeometryPiece {
  start_utc_min: number;
  end_utc_min: number;
  start_local_min: number;
  end_local_min: number;
  offset_min: number;
}

export interface Slice {
  key: string;
  event_uid: string;
  event_no: number;
  calendar_id: number;
  calendar_name: string;
  color: string;
  title: string;
  description: string;
  created_zone_id: string;
  revision: number;
  date: string;
  start_utc_min: number;
  end_utc_min: number;
  start_local_min: number;
  end_local_min: number;
  layout_start: number;
  layout_end: number;
  geometry: GeometryPiece[];
}

export interface Anomaly {
  kind: 'gap' | 'fold';
  start_min: number;
  end_min: number;
  segments?: number[];
  candidates?: Candidate[];
}

export interface LayoutAssignment {
  key: string;
  event_uid: string;
  event_no: number;
  group_id: number;
  col: number;
  cols: number;
  start: number;
  end: number;
}

export interface LayoutGroup {
  group_id: number;
  item_keys: string[];
  event_uids: string[];
  max_columns: number;
  range_start: number;
  range_end: number;
}

export interface DayPayload {
  date: string;
  anomalies: Anomaly[];
  slices: Slice[];
  layout: {
    items: Array<Record<string, unknown>>;
    groups: LayoutGroup[];
    assignments: Record<string, LayoutAssignment>;
  };
  layout_problems: string[];
}

export interface GridResponse {
  zone: { id: string; name: string };
  start_date: string;
  days: number;
  end_date: string;
  table_epoch_utc: string;
  days_payload: DayPayload[];
  events: EventInfo[];
  conflict_pairs: Array<{ event_uid_a: string; event_uid_b: string }>;
}

export interface LocalTimeInput {
  date: string;
  minute_of_day: number;
  choice?: 'earlier' | 'later' | number | null;
}

export interface EventCreateBody {
  calendar_id: number;
  title: string;
  description?: string;
  created_zone_id: string;
  start: LocalTimeInput;
  end: LocalTimeInput;
  operation_id?: string;
}

export interface EventUpdateBody {
  title?: string;
  description?: string;
  calendar_id?: number;
  created_zone_id?: string;
  start?: LocalTimeInput;
  end?: LocalTimeInput;
  start_utc_min?: number;
  end_utc_min?: number;
  expected_revision?: number;
  operation_id?: string;
}

export interface MutationResult {
  event: EventInfo;
  conflicts?: EventInfo[];
  conflict_count?: number;
  operation_id?: string;
}

// ---------------- 共同空闲建议（feature-2） ----------------

export interface PenaltyTier {
  start_min: number;
  end_min: number;
  penalty: number;
}

export interface WorkInterval {
  start_date: string;
  start_min: number;
  end_date?: string | null;
  end_min: number;
  start_choice?: 'earlier' | 'later' | number | null;
  end_choice?: 'earlier' | 'later' | number | null;
}

export interface WorkIssue {
  code: 'ENDPOINT_NONEXISTENT' | 'ENDPOINT_AMBIGUOUS';
  endpoint: 'start' | 'end';
  date: string;
  minute_of_day: number;
  local_min: number;
  message: string;
  candidates?: Candidate[];
}

export interface BusyFeedSummary {
  grant_id?: number | null;
  grant_status: string;
  owner_id?: number | null;
  revision?: number | null;
  coverage_start_utc_min?: number | null;
  coverage_end_utc_min?: number | null;
  interval_count?: number;
}

export interface SchedParticipant {
  id: number;
  client_key: string;
  user_id: number | null;
  grant_id: number | null;
  label: string;
  source_zone_id: string;
  work_intervals: WorkInterval[];
  penalty_table: PenaltyTier[];
  work_status: 'confirmed' | 'pending_verification' | string;
  work_windows_utc: number[][];
  work_issues: WorkIssue[];
  busy_feed: BusyFeedSummary | null;
}

export interface SchedRequest {
  id: number;
  seed_key?: string | null;
  title: string;
  organizer_id: number;
  search_start_utc_min: number;
  search_end_utc_min: number;
  duration_min: number;
  grid_min: number;
  top_n: number;
  require_full_coverage: boolean;
  created_at?: string | null;
  participants: SchedParticipant[];
}

export interface ParticipantCandidateDetail {
  key: string;
  label: string;
  source_zone_id: string;
  utc_start_min: number;
  local_date: string | null;
  local_minute_of_day: number | null;
  local_label: string | null;
  offset_min: number | null;
  penalty: number;
  penalty_match: PenaltyTier | null;
  work_window_hit_utc: number[] | null;
  busy_overlaps: Array<{ segment_key: string; start_utc_min: number; end_utc_min: number }>;
  coverage_inside: boolean;
}

export interface SchedCandidate {
  start_utc_min: number;
  end_utc_min: number;
  grid_index: number;
  penalty_total: number;
  coverage_unknown: boolean;
  persons: ParticipantCandidateDetail[];
}

export interface SchedSnapshot {
  participant_id: number;
  client_key: string;
  label: string;
  user_id: number | null;
  grant_id: number | null;
  grant_status: string;
  owner_id: number | null;
  revision: number | null;
  snapshot_hash: string | null;
  coverage_start_utc_min: number | null;
  coverage_end_utc_min: number | null;
  busy_interval_count: number;
}

export interface SchedWorkSummary {
  participant_id: number;
  label: string;
  source_zone_id: string;
  work_status: string;
  windows_utc: number[][];
  issues: WorkIssue[];
}

export interface SuggestionResult {
  suggestion_id?: number;
  candidates: SchedCandidate[];
  total_valid: number;
  returned: number;
  stats: Record<string, number>;
  sort: string[];
  request: {
    id: number;
    title: string;
    search_start_utc_min: number;
    search_end_utc_min: number;
    duration_min: number;
    grid_min: number;
    top_n: number;
    require_full_coverage: boolean;
  };
  snapshots: SchedSnapshot[];
  work: SchedWorkSummary[];
  generated_at?: string;
}

export interface BusyFreeFeed {
  owner: { id: number; username: string; display_name: string };
  revision: number;
  coverage_start_utc_min: number | null;
  coverage_end_utc_min: number | null;
  intervals: Array<{ segment_key: string; start_utc_min: number; end_utc_min: number }>;
  field_policy: string;
}

export interface BusyGrantInfo {
  id: number;
  grantor_id: number;
  grantee_id: number;
  grantor_username?: string | null;
  grantor_display_name?: string | null;
  grantee_username?: string | null;
  grantee_display_name?: string | null;
  status: 'active' | 'revoked' | string;
  created_at?: string | null;
  revoked_at?: string | null;
  seed_key?: string | null;
}

export interface RevalidationCheck {
  key: string;
  label: string;
  source_zone_id: string;
  grant_status: string;
  baseline_revision: number | null;
  current_revision: number | null;
  revision_changed: boolean;
  work_ok: boolean;
  overlapping_segments: Array<{ segment_key: string; start_utc_min: number; end_utc_min: number }>;
  coverage_ok: boolean;
  state: string;
  message?: string;
}

export interface RevalidationReport {
  ok: boolean;
  start_utc_min: number;
  end_utc_min: number;
  revision_changed_any: boolean;
  checks: RevalidationCheck[];
}

export interface SchedDraft {
  id: number;
  request_id: number | null;
  suggestion_id: number | null;
  organizer_id: number;
  calendar_id: number | null;
  title: string;
  description: string;
  organizer_zone_id: string;
  start_utc_min: number;
  end_utc_min: number;
  duration_min: number;
  status: 'draft' | 'invalidated' | 'created' | string;
  event_uid: string | null;
  last_check: { ok: boolean; revision_changed_any: boolean; checked_at: string; checks: unknown[] } | null;
  created_at?: string | null;
  updated_at?: string | null;
}

export interface SchedRequestCreateBody {
  title: string;
  search_start_utc_min: number;
  search_end_utc_min: number;
  duration_min: number;
  grid_min: number;
  top_n?: number;
  require_full_coverage?: boolean;
  participants: Array<{
    client_key?: string;
    user_id?: number | null;
    grant_id?: number | null;
    label: string;
    source_zone_id: string;
    work_intervals: WorkInterval[];
    penalty_table?: PenaltyTier[];
  }>;
}

export class ApiClientError extends Error {
  status: number;
  detail: unknown;
  constructor(status: number, detail: unknown) {
    const d = detail as { message?: string; error?: string } | null;
    super(d?.message || `请求失败 (${status})`);
    this.name = 'ApiClientError';
    this.status = status;
    this.detail = detail;
  }
  get errorCode(): string | undefined {
    return (this.detail as { error?: string } | null)?.error;
  }
}

export function newOperationId(): string {
  const rnd =
    typeof crypto !== 'undefined' && 'randomUUID' in crypto
      ? crypto.randomUUID().replace(/-/g, '')
      : `${Date.now().toString(16)}${Math.random().toString(16).slice(2)}`;
  return `op-${rnd}`;
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}
export function saveAuth(token: string, user: UserInfo): void {
  localStorage.setItem(TOKEN_KEY, token);
  localStorage.setItem(USER_KEY, JSON.stringify(user));
}
export function loadUser(): UserInfo | null {
  try {
    const raw = localStorage.getItem(USER_KEY);
    return raw ? (JSON.parse(raw) as UserInfo) : null;
  } catch {
    return null;
  }
}
export function clearAuth(): void {
  localStorage.removeItem(TOKEN_KEY);
  localStorage.removeItem(USER_KEY);
}

async function request<T>(method: string, path: string, body?: unknown, operationId?: string): Promise<T> {
  const headers: Record<string, string> = {};
  if (body !== undefined) headers['Content-Type'] = 'application/json';
  const token = getToken();
  if (token) headers.Authorization = `Bearer ${token}`;
  if (operationId) headers['X-Operation-Id'] = operationId;
  let res: Response;
  try {
    res = await fetch(`/api${path}`, {
      method,
      headers,
      body: body !== undefined ? JSON.stringify(body) : undefined,
    });
  } catch (networkErr) {
    throw new ApiClientError(0, { error: 'NETWORK_ERROR', message: `网络请求失败：${(networkErr as Error).message}` });
  }
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    // 令牌失效：清理本地会话并通知 App 回到登录页（登录/注册接口的 401 除外）
    if (res.status === 401 && !path.startsWith('/auth/')) {
      clearAuth();
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new Event('ftc:unauthorized'));
      }
    }
    throw new ApiClientError(res.status, data?.detail ?? data);
  }
  return data as T;
}

export const api = {
  register: (username: string, displayName: string, password: string) =>
    request<{ token: string; user: UserInfo }>('POST', '/auth/register', {
      username,
      display_name: displayName,
      password,
    }),
  login: (username: string, password: string) =>
    request<{ token: string; user: UserInfo }>('POST', '/auth/login', { username, password }),
  me: () => request<UserInfo>('GET', '/auth/me'),
  logout: () => request<{ ok: boolean }>('POST', '/auth/logout'),

  table: () => request<OffsetTable>('GET', '/tz/table'),
  resolveLocal: (zoneId: string, date: string, minuteOfDay: number) =>
    request<{ count: number; status: string; solutions: Candidate[] }>('POST', '/tz/resolve-local', {
      zone_id: zoneId,
      date,
      minute_of_day: minuteOfDay,
    }),

  calendars: () => request<{ calendars: CalendarInfo[] }>('GET', '/calendars'),
  createCalendar: (name: string, color: string) =>
    request<{ calendar: CalendarInfo }>('POST', '/calendars', { name, color }),
  updateCalendar: (id: number, patch: Partial<Pick<CalendarInfo, 'name' | 'color' | 'is_visible'>>) =>
    request<{ calendar: CalendarInfo }>('PATCH', `/calendars/${id}`, patch),
  deleteCalendar: (id: number) => request<{ ok: boolean }>('DELETE', `/calendars/${id}`),

  events: (params?: Record<string, number>) => {
    const qs = params ? '?' + new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString() : '';
    return request<{ events: EventInfo[] }>('GET', `/events${qs}`);
  },
  event: (uid: string) => request<{ event: EventInfo; conflicts: EventInfo[] }>('GET', `/events/${uid}`),
  createEvent: (body: EventCreateBody, opId?: string) =>
    request<MutationResult>('POST', '/events', body, opId ?? body.operation_id),
  updateEvent: (uid: string, body: EventUpdateBody, opId?: string) =>
    request<MutationResult>('PATCH', `/events/${uid}`, body, opId ?? body.operation_id),
  moveEvent: (uid: string, body: { start_utc_min: number; duration_min?: number; expected_revision?: number; operation_id?: string }, opId?: string) =>
    request<MutationResult>('POST', `/events/${uid}/move`, body, opId ?? body.operation_id),
  deleteEvent: (uid: string, operationId?: string, expectedRevision?: number) =>
    request<{ ok: boolean; deleted_uid: string; operation_id: string }>(
      'DELETE',
      `/events/${uid}${expectedRevision !== undefined ? `?expected_revision=${expectedRevision}` : ''}`,
      undefined,
      operationId,
    ),
  operation: (opId: string) =>
    request<{ operation_id: string; kind: string; status_code: number; completed: boolean; response: unknown }>(
      'GET',
      `/operations/${encodeURIComponent(opId)}`,
    ),

  grid: (zoneId: string, startDate: string, days: number, calendarId?: number | null) => {
    const p = new URLSearchParams({ zone_id: zoneId, start_date: startDate, days: String(days) });
    if (calendarId != null) p.set('calendar_id', String(calendarId));
    return request<GridResponse>('GET', `/calendar/grid?${p.toString()}`);
  },
  dayLayout: (zoneId: string, date: string, calendarId?: number | null) => {
    const p = new URLSearchParams({ zone_id: zoneId, date });
    if (calendarId != null) p.set('calendar_id', String(calendarId));
    return request<{ zone: { id: string; name: string }; day: DayPayload; conflict_pairs: unknown[] }>(
      'GET',
      `/calendar/day-layout?${p.toString()}`,
    );
  },

  // ---- 共同空闲建议 ----
  schedRequests: () => request<{ requests: SchedRequest[] }>('GET', '/scheduling/requests'),
  schedRequest: (id: number) => request<{ request: SchedRequest }>('GET', `/scheduling/requests/${id}`),
  createSchedRequest: (body: SchedRequestCreateBody) =>
    request<{ request: SchedRequest }>('POST', '/scheduling/requests', body),
  deleteSchedRequest: (id: number) =>
    request<{ ok: boolean; deleted_request_id: number }>('DELETE', `/scheduling/requests/${id}`),
  suggest: (requestId: number, opts?: { top_n?: number; require_full_coverage?: boolean }) =>
    request<SuggestionResult>('POST', `/scheduling/requests/${requestId}/suggest`, opts ?? {}),
  schedSuggestion: (id: number) =>
    request<{ suggestion_id: number; request_id: number; created_at: string; result: SuggestionResult }>(
      'GET',
      `/scheduling/suggestions/${id}`,
    ),

  schedGrants: () => request<{ grants: BusyGrantInfo[] }>('GET', '/scheduling/grants'),
  createGrant: (granteeUsername: string) =>
    request<{ grant: BusyGrantInfo }>('POST', '/scheduling/grants', { grantee_username: granteeUsername }),
  revokeGrant: (grantId: number) =>
    request<{ ok: boolean; grant: BusyGrantInfo; deleted_suggestion_caches: number }>(
      'POST',
      `/scheduling/grants/${grantId}/revoke`,
    ),

  busyFree: (ownerId: number) => request<BusyFreeFeed>('GET', `/scheduling/busy-free/${ownerId}`),
  busyBlocks: () =>
    request<{
      owner_id: number;
      revision: number;
      coverage_start_utc_min: number | null;
      coverage_end_utc_min: number | null;
      blocks: Array<{ segment_key: string; start_utc_min: number; end_utc_min: number }>;
    }>('GET', '/scheduling/busy-blocks'),
  addBusyBlock: (body: { start_utc_min: number; end_utc_min: number; segment_key?: string }) =>
    request<{ block: { segment_key: string; start_utc_min: number; end_utc_min: number }; revision: number }>(
      'POST',
      '/scheduling/busy-blocks',
      body,
    ),
  deleteBusyBlock: (segmentKey: string) =>
    request<{ ok: boolean; segment_key: string; revision: number }>(
      'DELETE',
      `/scheduling/busy-blocks/${encodeURIComponent(segmentKey)}`,
    ),
  setBusyCoverage: (body: { coverage_start_utc_min: number | null; coverage_end_utc_min: number | null }) =>
    request<{ coverage_start_utc_min: number | null; coverage_end_utc_min: number | null; revision: number }>(
      'PUT',
      '/scheduling/busy-coverage',
      body,
    ),

  schedDrafts: () => request<{ drafts: SchedDraft[] }>('GET', '/scheduling/drafts'),
  createSchedDraft: (body: {
    suggestion_id: number;
    start_utc_min: number;
    title: string;
    description?: string;
    calendar_id?: number | null;
    organizer_zone_id?: string;
  }) => request<{ draft: SchedDraft }>('POST', '/scheduling/drafts', body),
  schedDraft: (id: number) => request<{ draft: SchedDraft }>('GET', `/scheduling/drafts/${id}`),
  revalidateDraft: (id: number) =>
    request<{ draft: SchedDraft; revalidation: RevalidationReport }>(
      'POST',
      `/scheduling/drafts/${id}/revalidate`,
      {},
    ),
  createEventFromDraft: (id: number, calendarId?: number | null) =>
    request<{ draft: SchedDraft; event: EventInfo; revalidation: RevalidationReport; idempotent?: boolean }>(
      'POST',
      `/scheduling/drafts/${id}/create-event`,
      { calendar_id: calendarId ?? null },
    ),
  deleteSchedDraft: (id: number) =>
    request<{ ok: boolean; deleted_draft_id: number }>('DELETE', `/scheduling/drafts/${id}`),
};
