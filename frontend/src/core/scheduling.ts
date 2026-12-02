/**
 * 共同空闲建议引擎（前端镜像，与 backend/app/scheduling.py 语义一致）。
 *
 * 纯函数、不依赖浏览器时区：所有换算走 core/tz.ts 的虚构偏移表。
 * 坐标为自 epoch 起算的 UTC 整数分钟；区间左闭右开，端点相接允许。
 */

import {
  dayIndex,
  getZone,
  resolveLocal,
  utcToLocal,
  MINUTES_PER_DAY,
  type OffsetTable,
  type OffsetZone,
  type Candidate as TzCandidate,
} from './tz';

export class SchedulingError extends Error {}

// ---------------- 罚分区间表 ----------------

export interface PenaltyTier {
  start_min: number;
  end_min: number;
  penalty: number;
}

export function parsePenaltyTable(raw: Array<{ start_min: number; end_min: number; penalty: number }>): PenaltyTier[] {
  const tiers = (raw ?? []).map((item, i) => {
    const sm = Number(item.start_min);
    const em = Number(item.end_min);
    const pen = Number(item.penalty);
    if (!Number.isInteger(sm) || !Number.isInteger(em) || !Number.isInteger(pen)) {
      throw new SchedulingError(`罚分表第 ${i + 1} 段字段非法`);
    }
    if (!(sm >= 0 && sm < MINUTES_PER_DAY && em >= 1 && em <= MINUTES_PER_DAY && sm < em)) {
      throw new SchedulingError(`罚分表第 ${i + 1} 段区间非法 [${sm},${em})`);
    }
    if (pen < 0) throw new SchedulingError(`罚分表第 ${i + 1} 段罚分为负`);
    return { start_min: sm, end_min: em, penalty: pen };
  });
  tiers.sort((a, b) => a.start_min - b.start_min);
  for (let i = 1; i < tiers.length; i++) {
    if (tiers[i].start_min < tiers[i - 1].end_min) {
      throw new SchedulingError('罚分区间重叠');
    }
  }
  return tiers;
}

export function penaltyForMinute(
  tiers: PenaltyTier[],
  minuteOfDay: number | null,
): { penalty: number; match: PenaltyTier | null } {
  if (minuteOfDay === null || minuteOfDay === undefined) return { penalty: 0, match: null };
  for (const t of tiers) {
    if (t.start_min <= minuteOfDay && minuteOfDay < t.end_min) {
      return { penalty: t.penalty, match: t };
    }
  }
  return { penalty: 0, match: null };
}

// ---------------- 工作区间解析 ----------------

export interface WorkIntervalSpec {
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
  candidates?: TzCandidate[];
}

export interface ResolvedWorkInterval {
  status: 'confirmed' | 'pending_verification';
  window_utc: [number, number] | null;
  normalized: {
    start_date: string;
    start_min: number;
    end_date: string;
    end_min: number;
    crosses_midnight: boolean;
    pieces: Array<{ date: string; start_min: number; end_min: number }>;
  };
  issues: WorkIssue[];
}

function nextDate(dateStr: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(dateStr);
  if (!m) throw new SchedulingError(`非法日期 ${dateStr}`);
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3]) + 1));
  const p = (n: number) => String(n).padStart(2, '0');
  return `${d.getUTCFullYear()}-${p(d.getUTCMonth() + 1)}-${p(d.getUTCDate())}`;
}

export function normalizeWorkInterval(spec: WorkIntervalSpec): ResolvedWorkInterval['normalized'] {
  const sd = spec.start_date;
  const sm = spec.start_min;
  const em = spec.end_min;
  if (!/^\d{4}-\d{2}-\d{2}$/.test(sd)) throw new SchedulingError(`非法工作日期 ${sd}`);
  if (!Number.isInteger(sm) || sm < 0 || sm >= MINUTES_PER_DAY) throw new SchedulingError('工作开始分钟非法');
  if (!Number.isInteger(em) || em < 0 || em >= MINUTES_PER_DAY) throw new SchedulingError('工作结束分钟非法');
  let ed = spec.end_date ?? sd;
  let crosses = false;
  if (!spec.end_date) {
    if (em < sm) {
      ed = nextDate(sd);
      crosses = true;
    } else if (em === sm) {
      throw new SchedulingError('工作区间起止分钟相同且未给结束日期，视为零长区间');
    }
  } else if (!/^\d{4}-\d{2}-\d{2}$/.test(ed)) {
    throw new SchedulingError(`非法工作结束日期 ${ed}`);
  }
  const pieces =
    ed !== sd
      ? [
          { date: sd, start_min: sm, end_min: MINUTES_PER_DAY },
          { date: ed, start_min: 0, end_min: em },
        ]
      : [{ date: sd, start_min: sm, end_min: em }];
  return { start_date: sd, start_min: sm, end_date: ed, end_min: em, crosses_midnight: crosses || ed !== sd, pieces };
}

function resolveEndpoint(
  table: OffsetTable,
  zone: OffsetZone,
  dateStr: string,
  minute: number,
  choice: WorkIntervalSpec['start_choice'],
  endpoint: 'start' | 'end',
): { candidate: TzCandidate | null; issue: WorkIssue | null } {
  const dayIdx = dayIndex(dateStr, table);
  const localMin = dayIdx * MINUTES_PER_DAY + minute;
  const candidates = resolveLocal(zone, localMin, table);
  const hhmm = `${String(Math.floor(minute / 60)).padStart(2, '0')}:${String(minute % 60).padStart(2, '0')}`;
  if (candidates.length === 0) {
    return {
      candidate: null,
      issue: {
        code: 'ENDPOINT_NONEXISTENT', endpoint, date: dateStr, minute_of_day: minute, local_min: localMin,
        message: `${endpoint} 端本地 ${dateStr} ${hhmm} 在偏移表中零解（跳变空缺），工作窗资料待核`,
      },
    };
  }
  if (choice === null || choice === undefined) {
    if (candidates.length >= 2) {
      return {
        candidate: null,
        issue: {
          code: 'ENDPOINT_AMBIGUOUS', endpoint, date: dateStr, minute_of_day: minute, local_min: localMin,
          message: `${endpoint} 端本地 ${dateStr} ${hhmm} 有 ${candidates.length} 个 UTC 解，需明确早/晚策略`,
          candidates,
        },
      };
    }
    return { candidate: candidates[0], issue: null };
  }
  if (typeof choice === 'number') {
    const c = candidates.find((x) => x.utc_min === choice);
    if (!c) throw new SchedulingError(`选择的 utc_min=${choice} 不在候选中`);
    return { candidate: c, issue: null };
  }
  return { candidate: choice === 'earlier' ? candidates[0] : candidates[candidates.length - 1], issue: null };
}

export function resolveWorkInterval(table: OffsetTable, zone: OffsetZone, spec: WorkIntervalSpec): ResolvedWorkInterval {
  const norm = normalizeWorkInterval(spec);
  const issues: WorkIssue[] = [];
  const s = resolveEndpoint(table, zone, norm.start_date, norm.start_min, spec.start_choice ?? null, 'start');
  const e = resolveEndpoint(table, zone, norm.end_date, norm.end_min, spec.end_choice ?? null, 'end');
  if (s.issue) issues.push(s.issue);
  if (e.issue) issues.push(e.issue);
  if (issues.length > 0 || !s.candidate || !e.candidate) {
    return { status: 'pending_verification', window_utc: null, normalized: norm, issues };
  }
  if (e.candidate.utc_min <= s.candidate.utc_min) {
    throw new SchedulingError('工作区间终点 UTC 不晚于起点 UTC');
  }
  return {
    status: 'confirmed',
    window_utc: [s.candidate.utc_min, e.candidate.utc_min],
    normalized: norm,
    issues: [],
  };
}

export function mergeWindows(windows: Array<[number, number] | number[]>): Array<[number, number]> {
  const ordered = windows
    .map((w) => [Number(w[0]), Number(w[1])] as [number, number])
    .filter(([s, e]) => e > s)
    .sort((a, b) => a[0] - b[0]);
  const merged: Array<[number, number]> = [];
  for (const [s, e] of ordered) {
    const last = merged[merged.length - 1];
    if (last && s <= last[1]) {
      if (e > last[1]) last[1] = e;
    } else {
      merged.push([s, e]);
    }
  }
  return merged;
}

// ---------------- 候选枚举 ----------------

export interface BusyInterval {
  segment_key: string;
  start_utc_min: number;
  end_utc_min: number;
}

export interface PersonInput {
  key: string;
  label: string;
  source_zone_id: string;
  windows_utc: Array<[number, number]>;
  penalty_table: PenaltyTier[];
  busy_intervals?: BusyInterval[];
  coverage_start_utc_min?: number | null;
  coverage_end_utc_min?: number | null;
}

export interface PersonCandidateDetail {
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
  work_window_hit_utc: [number, number] | null;
  busy_overlaps: BusyInterval[];
  coverage_inside: boolean;
}

export interface Candidate {
  start_utc_min: number;
  end_utc_min: number;
  grid_index: number;
  penalty_total: number;
  coverage_unknown: boolean;
  persons: PersonCandidateDetail[];
}

export interface EnumerateResult {
  candidates: Candidate[];
  total_valid: number;
  returned: number;
  stats: Record<string, number>;
}

function intervalsOverlap(aStart: number, aEnd: number, bStart: number, bEnd: number): boolean {
  return aStart < bEnd && bStart < aEnd;
}

export function enumerateCandidates(params: {
  table: OffsetTable;
  search_start_utc: number;
  search_end_utc: number;
  duration_min: number;
  grid_min: number;
  persons: PersonInput[];
  top_n?: number;
  require_full_coverage?: boolean;
}): EnumerateResult {
  const {
    table, search_start_utc: searchStart, search_end_utc: searchEnd,
    duration_min: duration, grid_min: grid, persons, top_n = 10, require_full_coverage = false,
  } = params;
  if (!Number.isInteger(duration) || duration <= 0) throw new SchedulingError('duration_min 必须是正整数');
  if (!Number.isInteger(grid) || grid <= 0) throw new SchedulingError('grid_min 必须是正整数');
  if (searchEnd <= searchStart) throw new SchedulingError('搜索窗终点必须严格晚于起点');
  if (top_n < 1) throw new SchedulingError('top_n 必须 >= 1');
  if (persons.length === 0) throw new SchedulingError('至少需要一位参与者');

  const zones = new Map(persons.map((p) => [p.source_zone_id, getZone(table, p.source_zone_id)]));
  const tiers = new Map(persons.map((p) => [p.key, parsePenaltyTable(p.penalty_table)]));

  const candidates: Candidate[] = [];
  const stats: Record<string, number> = {
    grid_points: 0, rejected_outside_work: 0, rejected_busy: 0,
    rejected_coverage_strict: 0, coverage_unknown_candidates: 0,
  };

  let k = 0;
  for (;;) {
    const s = searchStart + k * grid;
    if (s + duration > searchEnd) break;
    stats.grid_points += 1;
    const meetingEnd = s + duration;
    const details: PersonCandidateDetail[] = [];
    let workOk = true;
    let busyOk = true;
    let coverageStrictOk = true;
    let coverageUnknown = false;

    for (const p of persons) {
      const zone = zones.get(p.source_zone_id)!;
      const workHit = p.windows_utc.find(([ws, we]) => ws <= s && meetingEnd <= we) ?? null;
      if (!workHit) workOk = false;

      const busyHits = (p.busy_intervals ?? []).filter((b) =>
        intervalsOverlap(s, meetingEnd, b.start_utc_min, b.end_utc_min));
      if (busyHits.length > 0) busyOk = false;

      let coverageInside = true;
      if (p.coverage_start_utc_min !== null && p.coverage_start_utc_min !== undefined &&
          p.coverage_end_utc_min !== null && p.coverage_end_utc_min !== undefined) {
        const cs = p.coverage_start_utc_min;
        const ce = p.coverage_end_utc_min;
        if (!(cs <= s && meetingEnd <= ce)) {
          coverageInside = false;
          coverageUnknown = true;
          if (require_full_coverage) coverageStrictOk = false;
        }
      }

      let localInfo;
      try {
        localInfo = utcToLocal(zone, s, table);
      } catch {
        localInfo = { date: null, minute_of_day: null, local_label: null, offset_min: null };
      }
      const { penalty, match } = penaltyForMinute(tiers.get(p.key)!, localInfo.minute_of_day);
      details.push({
        key: p.key, label: p.label, source_zone_id: p.source_zone_id, utc_start_min: s,
        local_date: localInfo.date, local_minute_of_day: localInfo.minute_of_day,
        local_label: localInfo.local_label, offset_min: localInfo.offset_min,
        penalty, penalty_match: match, work_window_hit_utc: workHit,
        busy_overlaps: busyHits, coverage_inside: coverageInside,
      });
    }

    if (!workOk) { stats.rejected_outside_work += 1; k += 1; continue; }
    if (!busyOk) { stats.rejected_busy += 1; k += 1; continue; }
    if (!coverageStrictOk) { stats.rejected_coverage_strict += 1; k += 1; continue; }

    const total = details.reduce((acc, d) => acc + d.penalty, 0);
    if (coverageUnknown) stats.coverage_unknown_candidates += 1;
    candidates.push({
      start_utc_min: s, end_utc_min: meetingEnd, grid_index: k,
      penalty_total: total, coverage_unknown: coverageUnknown, persons: details,
    });
    k += 1;
  }

  candidates.sort((a, b) => a.penalty_total - b.penalty_total || a.start_utc_min - b.start_utc_min);
  return {
    candidates: candidates.slice(0, top_n),
    total_valid: candidates.length,
    returned: Math.min(top_n, candidates.length),
    stats,
  };
}
