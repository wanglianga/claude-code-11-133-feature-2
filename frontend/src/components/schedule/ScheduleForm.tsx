import { useState } from 'react';
import {
  ApiClientError,
  api,
  type OffsetTable,
  type PenaltyTier,
  type SchedRequest,
  type WorkInterval,
} from '../../api/client';
import { localMinFromDateTime } from '../../core/tz';
import { hhmmToMin } from '../../utils/date';

type Notify = (text: string, kind?: 'info' | 'success' | 'error') => void;

interface IntervalForm {
  id: string;
  startDate: string;
  startTime: string;
  endDate: string;
  endTime: string;
  startChoice: '' | 'earlier' | 'later';
  endChoice: '' | 'earlier' | 'later';
}

interface TierForm {
  id: string;
  start: string;
  end: string;
  penalty: string;
}

interface ParticipantForm {
  id: string;
  label: string;
  zoneId: string;
  intervals: IntervalForm[];
  tiers: TierForm[];
}

interface FormState {
  title: string;
  startDate: string;
  startTime: string;
  endDate: string;
  endTime: string;
  duration: string;
  grid: string;
  topN: string;
  strict: boolean;
  participants: ParticipantForm[];
}

let seq = 1;
const nid = () => `f${Date.now().toString(36)}-${seq++}`;

function interval(startDate: string, startTime: string, endTime: string, endDate?: string): IntervalForm {
  return {
    id: nid(), startDate, startTime, endDate: endDate ?? startDate, endTime,
    startChoice: '', endChoice: '',
  };
}

function defaultForm(): FormState {
  return {
    title: '新的跨区一小时对齐',
    startDate: '2026-01-05', startTime: '00:00',
    endDate: '2026-01-12', endTime: '00:00',
    duration: '60', grid: '15', topN: '10', strict: false,
    participants: [
      {
        id: nid(), label: '同事 A', zoneId: 'FIC-BETA',
        intervals: [interval('2026-01-05', '09:00', '18:00')],
        tiers: [
          { id: nid(), start: '00:00', end: '09:00', penalty: '5' },
          { id: nid(), start: '09:00', end: '18:00', penalty: '0' },
          { id: nid(), start: '18:00', end: '24:00', penalty: '8' },
        ],
      },
      {
        id: nid(), label: '同事 B', zoneId: 'FIC-GAMMA',
        intervals: [interval('2026-01-05', '09:00', '18:00')],
        tiers: [],
      },
    ],
  };
}

/** 题目固定教学例：A 确认窗 UTC [0,120)（Beta 本地 2026-01-01 07:00-09:00），
 *  B 确认窗 UTC [30,90)（Gamma 本地 2025-12-31 19:30-20:30），30 分钟会、网格 15。 */
function abExampleForm(): FormState {
  return {
    title: '题目 A/B 示例：A[0,120) ∩ B[30,90)，30 分钟 / 网格 15',
    startDate: '2026-01-01', startTime: '00:00',
    endDate: '2026-01-01', endTime: '02:00',
    duration: '30', grid: '15', topN: '10', strict: false,
    participants: [
      {
        id: nid(), label: 'A（Beta +420，本地 07:00-09:00 → UTC[0,120)）', zoneId: 'FIC-BETA',
        intervals: [interval('2026-01-01', '07:00', '09:00')],
        tiers: [],
      },
      {
        id: nid(), label: 'B（Gamma -300，前一日 19:30-20:30 → UTC[30,90)）', zoneId: 'FIC-GAMMA',
        intervals: [interval('2025-12-31', '19:30', '20:30', '2025-12-31')],
        tiers: [],
      },
    ],
  };
}

interface Props {
  table: OffsetTable;
  notify: Notify;
  onCancel: () => void;
  onCreated: (r: SchedRequest) => void;
}

export default function ScheduleForm({ table, notify, onCancel, onCreated }: Props) {
  const [form, setForm] = useState<FormState>(defaultForm);
  const [submitting, setSubmitting] = useState(false);

  const set = <K extends keyof FormState>(key: K, value: FormState[K]) =>
    setForm((f) => ({ ...f, [key]: value }));

  function updateParticipant(id: string, patch: Partial<ParticipantForm>) {
    setForm((f) => ({
      ...f,
      participants: f.participants.map((p) => (p.id === id ? { ...p, ...patch } : p)),
    }));
  }
  function addParticipant() {
    setForm((f) => ({
      ...f,
      participants: [
        ...f.participants,
        { id: nid(), label: `同事 ${f.participants.length + 1}`, zoneId: table.zones[0]?.id ?? 'FIC-ALPHA',
          intervals: [interval('2026-01-05', '09:00', '18:00')], tiers: [] },
      ],
    }));
  }
  function removeParticipant(id: string) {
    setForm((f) => ({ ...f, participants: f.participants.filter((p) => p.id !== id) }));
  }

  function updateInterval(pid: string, iid: string, patch: Partial<IntervalForm>) {
    setForm((f) => ({
      ...f,
      participants: f.participants.map((p) =>
        p.id !== pid ? p : {
          ...p,
          intervals: p.intervals.map((iv) => (iv.id === iid ? { ...iv, ...patch } : iv)),
        }),
    }));
  }
  function addInterval(pid: string) {
    setForm((f) => ({
      ...f,
      participants: f.participants.map((p) =>
        p.id === pid ? { ...p, intervals: [...p.intervals, interval('2026-01-05', '13:00', '17:00')] } : p),
    }));
  }
  function removeInterval(pid: string, iid: string) {
    setForm((f) => ({
      ...f,
      participants: f.participants.map((p) =>
        p.id === pid ? { ...p, intervals: p.intervals.filter((iv) => iv.id !== iid) } : p),
    }));
  }

  function updateTier(pid: string, tid: string, patch: Partial<TierForm>) {
    setForm((f) => ({
      ...f,
      participants: f.participants.map((p) =>
        p.id !== pid ? p : { ...p, tiers: p.tiers.map((t) => (t.id === tid ? { ...t, ...patch } : t)) }),
    }));
  }
  function addTier(pid: string) {
    setForm((f) => ({
      ...f,
      participants: f.participants.map((p) =>
        p.id === pid ? { ...p, tiers: [...p.tiers, { id: nid(), start: '12:00', end: '14:00', penalty: '2' }] } : p),
    }));
  }
  function removeTier(pid: string, tid: string) {
    setForm((f) => ({
      ...f,
      participants: f.participants.map((p) =>
        p.id === pid ? { ...p, tiers: p.tiers.filter((t) => t.id !== tid) } : p),
    }));
  }

  async function submit() {
    if (!form.title.trim()) return notify('请填写征询标题', 'error');
    const duration = Number(form.duration);
    const grid = Number(form.grid);
    const topN = Number(form.topN);
    if (!Number.isInteger(duration) || duration <= 0) return notify('时长必须是正整数分钟', 'error');
    if (!Number.isInteger(grid) || grid <= 0) return notify('网格必须是正整数分钟', 'error');
    if (!Number.isInteger(topN) || topN < 1) return notify('候选数量 top_n 必须 ≥1', 'error');
    let searchStart: number;
    let searchEnd: number;
    try {
      searchStart = localMinFromDateTime(form.startDate, hhmmToMin(form.startTime), table);
      searchEnd = localMinFromDateTime(form.endDate, hhmmToMin(form.endTime), table);
    } catch {
      return notify('UTC 搜索窗日期/时间非法', 'error');
    }
    if (searchEnd <= searchStart) return notify('UTC 搜索窗终点必须晚于起点', 'error');
    if (form.participants.length === 0) return notify('至少添加一位参与者', 'error');
    if (form.participants.some((p) => !p.label.trim())) return notify('每位参与者都需要填写称呼', 'error');
    if (form.participants.some((p) => p.intervals.length === 0 || p.intervals.some((iv) => !iv.startDate || !iv.endDate || !iv.startTime || !iv.endTime))) {
      return notify('请完整填写每位参与者的工作区间日期与时间', 'error');
    }

    const participants = form.participants.map((p) => {
      const work_intervals: WorkInterval[] = p.intervals.map((iv) => ({
        start_date: iv.startDate,
        start_min: hhmmToMin(iv.startTime),
        end_date: iv.endDate,
        end_min: hhmmToMin(iv.endTime),
        ...(iv.startChoice ? { start_choice: iv.startChoice } : {}),
        ...(iv.endChoice ? { end_choice: iv.endChoice } : {}),
      }));
      const penalty_table: PenaltyTier[] = p.tiers
        .filter((t) => t.start && t.end)
        .map((t) => ({ start_min: hhmmToMin(t.start), end_min: hhmmToMin(t.end), penalty: Number(t.penalty || '0') }));
      return {
        client_key: p.label,
        label: p.label.trim(),
        source_zone_id: p.zoneId,
        work_intervals,
        penalty_table,
      };
    });

    setSubmitting(true);
    try {
      const r = await api.createSchedRequest({
        title: form.title.trim(),
        search_start_utc_min: searchStart,
        search_end_utc_min: searchEnd,
        duration_min: duration,
        grid_min: grid,
        top_n: topN,
        require_full_coverage: form.strict,
        participants,
      });
      notify(`征询「${r.request.title}」已创建，正在计算候选…`, 'success');
      onCreated(r.request);
    } catch (e) {
      const d = e instanceof ApiClientError ? (e.detail as { message?: string }) : null;
      notify(d?.message || (e instanceof Error ? e.message : '创建失败'), 'error');
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <section className="sch-card sch-form-card">
      <div className="sch-form-head">
        <h3>新建共同空闲征询</h3>
        <div className="sch-form-presets">
          <button type="button" className="btn ghost sm" onClick={() => setForm(abExampleForm())}>
            🎯 载入题目 A/B 示例（应得 30/45/60）
          </button>
          <button type="button" className="btn ghost sm" onClick={() => setForm(defaultForm())}>
            恢复周默认
          </button>
        </div>
      </div>

      <div className="sch-form-top">
        <div className="field sch-f-title">
          <label>征询标题</label>
          <input value={form.title} onChange={(e) => set('title', e.target.value)} maxLength={200} />
        </div>
        <div className="field">
          <label>搜索窗起（UTC 轴日期 + 时间）</label>
          <div className="sch-dt">
            <input type="date" value={form.startDate} onChange={(e) => set('startDate', e.target.value)} />
            <input type="time" value={form.startTime} onChange={(e) => set('startTime', e.target.value)} />
          </div>
        </div>
        <div className="field">
          <label>搜索窗止（UTC 轴日期 + 时间）</label>
          <div className="sch-dt">
            <input type="date" value={form.endDate} onChange={(e) => set('endDate', e.target.value)} />
            <input type="time" value={form.endTime} onChange={(e) => set('endTime', e.target.value)} />
          </div>
        </div>
        <div className="field sch-f-num">
          <label>时长（分钟，正整数）</label>
          <input type="number" min={1} value={form.duration} onChange={(e) => set('duration', e.target.value)} />
        </div>
        <div className="field sch-f-num">
          <label>网格（分钟）</label>
          <input type="number" min={1} value={form.grid} onChange={(e) => set('grid', e.target.value)} />
        </div>
        <div className="field sch-f-num">
          <label>返回前 N 个</label>
          <input type="number" min={1} max={100} value={form.topN} onChange={(e) => set('topN', e.target.value)} />
        </div>
        <label className="sch-check sch-f-strict">
          <input type="checkbox" checked={form.strict} onChange={(e) => set('strict', e.target.checked)} />
          严格要求忙闲全覆盖
        </label>
      </div>

      <div className="sch-form-participants">
        {form.participants.map((p, pi) => (
          <div key={p.id} className="sch-p-form">
            <div className="sch-p-form-head">
              <span className="sch-p-index">参与者 {pi + 1}</span>
              <input
                className="sch-p-label-input"
                value={p.label}
                onChange={(e) => updateParticipant(p.id, { label: e.target.value })}
                placeholder="姓名/称呼"
              />
              <select value={p.zoneId} onChange={(e) => updateParticipant(p.id, { zoneId: e.target.value })} title="源时区（罚分与当地时间均按此区）">
                {table.zones.map((z) => <option key={z.id} value={z.id}>{z.id} · {z.name.replace(/（.*?）/g, '')}</option>)}
              </select>
              <button type="button" className="btn ghost sm" onClick={() => removeParticipant(p.id)} disabled={form.participants.length <= 1}>移除</button>
            </div>

            <div className="sch-interval-list">
              {p.intervals.map((iv) => (
                <div key={iv.id} className="sch-interval-row">
                  <span className="sch-row-label">工作区间</span>
                  <input type="date" value={iv.startDate} onChange={(e) => updateInterval(p.id, iv.id, { startDate: e.target.value })} aria-label="开始日期" />
                  <input type="time" value={iv.startTime} onChange={(e) => updateInterval(p.id, iv.id, { startTime: e.target.value })} aria-label="开始时间" />
                  <span className="sch-dash">→</span>
                  <input type="date" value={iv.endDate} onChange={(e) => updateInterval(p.id, iv.id, { endDate: e.target.value })} aria-label="结束日期（跨午夜选次日）" />
                  <input type="time" value={iv.endTime} onChange={(e) => updateInterval(p.id, iv.id, { endTime: e.target.value })} aria-label="结束时间" />
                  <select value={iv.startChoice} onChange={(e) => updateInterval(p.id, iv.id, { startChoice: e.target.value as IntervalForm['startChoice'] })} title="起点两解策略">
                    <option value="">起点策略：自动/唯一</option>
                    <option value="earlier">起点两解选早一次</option>
                    <option value="later">起点两解选晚一次</option>
                  </select>
                  <select value={iv.endChoice} onChange={(e) => updateInterval(p.id, iv.id, { endChoice: e.target.value as IntervalForm['endChoice'] })} title="终点两解策略">
                    <option value="">终点策略：自动/唯一</option>
                    <option value="earlier">终点两解选早一次</option>
                    <option value="later">终点两解选晚一次</option>
                  </select>
                  <button type="button" className="btn ghost sm" onClick={() => removeInterval(p.id, iv.id)} disabled={p.intervals.length <= 1}>删区间</button>
                </div>
              ))}
              <button type="button" className="btn ghost sm" onClick={() => addInterval(p.id)}>+ 加一个工作区间（可跨午夜/多段）</button>
            </div>

            <details className="sch-tier-details">
              <summary>额外早晚偏好罚分表（按该人本地开始当日分钟命中；留空=全部 0 罚分）</summary>
              <div className="sch-tier-list">
                {p.tiers.map((t) => (
                  <div key={t.id} className="sch-tier-row">
                    <input type="time" value={t.start} onChange={(e) => updateTier(p.id, t.id, { start: e.target.value })} aria-label="罚分区间起" />
                    <span className="sch-dash">–</span>
                    <input type="time" value={t.end} onChange={(e) => updateTier(p.id, t.id, { end: e.target.value })} aria-label="罚分区间止" />
                    <input type="number" min={0} value={t.penalty} className="sch-pen-input" onChange={(e) => updateTier(p.id, t.id, { penalty: e.target.value })} aria-label="罚分" />
                    <span className="sch-row-label">分</span>
                    <button type="button" className="btn ghost sm" onClick={() => removeTier(p.id, t.id)}>删</button>
                  </div>
                ))}
                <button type="button" className="btn ghost sm" onClick={() => addTier(p.id)}>+ 加罚分区间</button>
              </div>
            </details>
          </div>
        ))}
        <button type="button" className="btn ghost sm" onClick={addParticipant}>+ 加一位参与者</button>
      </div>

      <div className="sch-form-foot">
        <span className="sch-note-inline">表单内参与者为inline工作窗资料（不挂忙闲授权时不核忙段）；种子征询已挂 ana/bo/chen 的授权忙闲。</span>
        <button className="btn ghost" onClick={onCancel}>取消</button>
        <button className="btn" disabled={submitting} onClick={() => void submit()}>
          {submitting ? '创建并计算…' : '创建征询并计算候选'}
        </button>
      </div>
    </section>
  );
}
