import { describe, expect, it } from 'vitest';
import { readFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { getZone, type OffsetTable } from './tz';
import {
  enumerateCandidates,
  mergeWindows,
  resolveWorkInterval,
  type PersonInput,
} from './scheduling';

const table = JSON.parse(
  readFileSync(resolve(process.cwd(), '../tz/offset_table.json'), 'utf-8'),
) as OffsetTable;
const beta = getZone(table, 'FIC-BETA');
const gamma = getZone(table, 'FIC-GAMMA');
const alpha = getZone(table, 'FIC-ALPHA');
const delta = getZone(table, 'FIC-DELTA');

function abPersons(penA: any[] = [], penB: any[] = []): PersonInput[] {
  const ra = resolveWorkInterval(table, beta, {
    start_date: '2026-01-01', start_min: 420, end_min: 540,
  }); // Beta +420 本地 07:00-09:00 -> UTC [0,120)
  const rb = resolveWorkInterval(table, gamma, {
    start_date: '2025-12-31', start_min: 1170, end_min: 1230,
  }); // Gamma -300 前一日 19:30-20:30 -> UTC [30,90)
  expect(ra.window_utc).toEqual([0, 120]);
  expect(rb.window_utc).toEqual([30, 90]);
  return [
    { key: 'A', label: 'A', source_zone_id: 'FIC-BETA', windows_utc: mergeWindows([ra.window_utc!]), penalty_table: penA },
    { key: 'B', label: 'B', source_zone_id: 'FIC-GAMMA', windows_utc: mergeWindows([rb.window_utc!]), penalty_table: penB },
  ];
}

describe('共同空闲引擎（TS 镜像）', () => {
  it('题目 A/B 例子：30 分钟会、网格 15 -> 候选起点 30/45/60，75 越 B 终点', () => {
    const res = enumerateCandidates({
      table, search_start_utc: 0, search_end_utc: 120,
      duration_min: 30, grid_min: 15, persons: abPersons(),
    });
    expect(res.candidates.map((c) => c.start_utc_min)).toEqual([30, 45, 60]);
    expect(res.total_valid).toBe(3);
    const c30 = res.candidates[0];
    expect(Object.fromEntries(c30.persons.map((p) => [p.label, p.local_label]))).toEqual({
      A: '2026-01-01 07:30',
      B: '2025-12-31 19:30',
    });
  });

  it('罚分按各人源时区本地开始分钟命中区间表，排序为 30(0)/60(2)/45(4)', () => {
    const penA = [
      { start_min: 0, end_min: 460, penalty: 0 },
      { start_min: 460, end_min: 470, penalty: 4 },
      { start_min: 470, end_min: 1440, penalty: 0 },
    ];
    const penB = [
      { start_min: 0, end_min: 1190, penalty: 0 },
      { start_min: 1190, end_min: 1440, penalty: 2 },
    ];
    const res = enumerateCandidates({
      table, search_start_utc: 0, search_end_utc: 120,
      duration_min: 30, grid_min: 15, persons: abPersons(penA, penB),
    });
    expect(res.candidates.map((c) => [c.start_utc_min, c.penalty_total])).toEqual([
      [30, 0], [60, 2], [45, 4],
    ]);
    const c45A = res.candidates.find((c) => c.start_utc_min === 45)!.persons.find((p) => p.key === 'A')!;
    expect(c45A.local_minute_of_day).toBe(465);
    expect(c45A.penalty).toBe(4);
    const c60B = res.candidates.find((c) => c.start_utc_min === 60)!.persons.find((p) => p.key === 'B')!;
    expect(c60B.local_minute_of_day).toBe(1200);
    expect(c60B.penalty).toBe(2);
  });

  it('忙区间半开边界：端点相接允许，相交拒绝', () => {
    const persons: PersonInput[] = [{
      key: 'A', label: 'A', source_zone_id: 'FIC-BETA', windows_utc: [[0, 200]],
      penalty_table: [], busy_intervals: [{ segment_key: 'b1', start_utc_min: 60, end_utc_min: 90 }],
    }];
    const res = enumerateCandidates({
      table, search_start_utc: 0, search_end_utc: 120,
      duration_min: 30, grid_min: 15, persons,
    });
    const starts = res.candidates.map((c) => c.start_utc_min);
    expect(starts).toContain(30);   // [30,60) 接忙段起点 60
    expect(starts).not.toContain(45); // [45,75) 交 [60,90)
    expect(starts).toContain(90);   // [90,120) 接忙段终点 90
  });

  it('跨午夜工作窗拆相邻日期并转 UTC（Delta 夜班 [8520,9000)）', () => {
    const r = resolveWorkInterval(table, delta, {
      start_date: '2026-01-06', start_min: 22 * 60,
      end_date: '2026-01-07', end_min: 6 * 60,
    });
    expect(r.status).toBe('confirmed');
    expect(r.window_utc).toEqual([8520, 9000]);
    expect(r.normalized.crosses_midnight).toBe(true);
    expect(r.normalized.pieces).toHaveLength(2);
  });

  it('零解端点标资料待核；两解端点需策略，选早/晚不自动拉长', () => {
    const gap = resolveWorkInterval(table, alpha, {
      start_date: '2026-01-01', start_min: 210, end_min: 600,
    });
    expect(gap.status).toBe('pending_verification');
    expect(gap.issues[0].code).toBe('ENDPOINT_NONEXISTENT');

    const fold = resolveWorkInterval(table, alpha, {
      start_date: '2026-01-01', start_min: 360, end_min: 600,
    });
    expect(fold.status).toBe('pending_verification');
    expect(fold.issues[0].code).toBe('ENDPOINT_AMBIGUOUS');
    expect(fold.issues[0].candidates!.map((c) => c.utc_min)).toEqual([240, 300]);

    const early = resolveWorkInterval(table, alpha, {
      start_date: '2026-01-01', start_min: 360, end_min: 600, start_choice: 'earlier',
    });
    const later = resolveWorkInterval(table, alpha, {
      start_date: '2026-01-01', start_min: 360, end_min: 600, start_choice: 'later',
    });
    expect(early.window_utc).toEqual([240, 540]);
    expect(later.window_utc).toEqual([300, 540]);
  });

  it('部分覆盖：覆盖外候选标 unknown；严格模式排除', () => {
    const persons: PersonInput[] = [{
      key: 'A', label: 'A', source_zone_id: 'FIC-BETA', windows_utc: [[0, 1000]],
      penalty_table: [], coverage_start_utc_min: 0, coverage_end_utc_min: 60,
    }];
    const loose = enumerateCandidates({
      table, search_start_utc: 0, search_end_utc: 120,
      duration_min: 30, grid_min: 15, persons,
    });
    const flags = new Map(loose.candidates.map((c) => [c.start_utc_min, c.coverage_unknown]));
    expect(flags.get(0)).toBe(false);
    expect(flags.get(30)).toBe(false);
    expect(flags.get(45)).toBe(true);
    const strict = enumerateCandidates({
      table, search_start_utc: 0, search_end_utc: 120,
      duration_min: 30, grid_min: 15, persons, require_full_coverage: true,
    });
    expect(strict.candidates.map((c) => c.start_utc_min)).toEqual([0, 15, 30]);
  });
});
