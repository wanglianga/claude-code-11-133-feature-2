import { useCallback, useEffect, useMemo, useState } from 'react';
import {
  ApiClientError,
  api,
  type BusyFreeFeed,
  type BusyGrantInfo,
  type CalendarInfo,
  type OffsetTable,
  type RevalidationReport,
  type SchedCandidate,
  type SchedDraft,
  type SchedRequest,
  type SuggestionResult,
  type UserInfo,
} from '../api/client';
import { formatUtcMin, localMinFromDateTime } from '../core/tz';
import { hhmmToMin, minToHHMM } from '../utils/date';
import ScheduleForm from './schedule/ScheduleForm';

type Notify = (text: string, kind?: 'info' | 'success' | 'error') => void;

interface Props {
  user: UserInfo;
  table: OffsetTable;
  calendars: CalendarInfo[];
  notify: Notify;
  onEventCreated?: () => void;
}

function fmtUtc(table: OffsetTable, min: number): string {
  return formatUtcMin(min, table).replace('T', ' ').replace('Z', ' UTC');
}

function errorDetail(e: unknown): { error?: string; message?: string; revalidation?: RevalidationReport } {
  if (e instanceof ApiClientError) {
    return (e.detail ?? {}) as { error?: string; message?: string; revalidation?: RevalidationReport };
  }
  return { message: e instanceof Error ? e.message : '请求失败' };
}

export default function SchedulePlanner({ user, table, calendars, notify, onEventCreated }: Props) {
  const [requests, setRequests] = useState<SchedRequest[]>([]);
  const [drafts, setDrafts] = useState<SchedDraft[]>([]);
  const [grants, setGrants] = useState<BusyGrantInfo[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  const [suggestion, setSuggestion] = useState<SuggestionResult | null>(null);
  const [suggesting, setSuggesting] = useState(false);
  const [strictCoverage, setStrictCoverage] = useState(false);
  const [showForm, setShowForm] = useState(false);
  const [reportMap, setReportMap] = useState<Record<number, RevalidationReport>>({});
  const [checkingDraft, setCheckingDraft] = useState<number | null>(null);
  const [creatingDraftEvent, setCreatingDraftEvent] = useState<number | null>(null);
  const [revokingId, setRevokingId] = useState<number | null>(null);
  const [draftModal, setDraftModal] = useState<{ candidate: SchedCandidate } | null>(null);
  const [draftTitle, setDraftTitle] = useState('');
  const [draftCalId, setDraftCalId] = useState<number | null>(null);
  const [draftSaving, setDraftSaving] = useState(false);
  const [feedModal, setFeedModal] = useState<{ ownerId: number; label: string } | null>(null);
  const [feed, setFeed] = useState<BusyFreeFeed | null>(null);
  const [feedLoading, setFeedLoading] = useState(false);

  const selected = useMemo(
    () => requests.find((r) => r.id === selectedId) ?? null,
    [requests, selectedId],
  );

  const loadAll = useCallback(async () => {
    try {
      const [rq, dr, gr] = await Promise.all([
        api.schedRequests(),
        api.schedDrafts(),
        api.schedGrants(),
      ]);
      setRequests(rq.requests);
      setDrafts(dr.drafts);
      setGrants(gr.grants);
    } catch (e) {
      notify(`排程数据加载失败：${errorDetail(e).message ?? ''}`, 'error');
    }
  }, [notify]);

  useEffect(() => {
    void loadAll();
  }, [loadAll]);

  const runSuggest = useCallback(
    async (rid: number, opts?: { top_n?: number; require_full_coverage?: boolean }) => {
      setSuggesting(true);
      try {
        const res = await api.suggest(rid, opts ?? {});
        setSuggestion(res);
        if (res.candidates.length === 0) {
          const pending = res.work.filter((w) => w.work_status !== 'confirmed');
          notify(
            pending.length
              ? `没有可排候选：${pending.map((w) => `${w.label}（${w.issues.map((i) => i.code).join('/')}）`).join('；')} 资料待核`
              : '当前参数下没有满足全部工作窗与忙闲约束的网格起点',
            'info',
          );
        } else {
          notify(`已枚举 ${res.stats.grid_points} 个网格点，得到 ${res.total_valid} 个可行候选，按罚分/起点返回前 ${res.returned} 个`, 'success');
        }
      } catch (e) {
        const d = errorDetail(e);
        setSuggestion(null);
        notify(d.message || '建议计算失败', 'error');
      } finally {
        setSuggesting(false);
      }
    },
    [notify],
  );

  function selectRequest(r: SchedRequest) {
    setSelectedId(r.id);
    setSuggestion(null);
    setReportMap({});
    setStrictCoverage(r.require_full_coverage);
    void runSuggest(r.id, { require_full_coverage: r.require_full_coverage });
  }

  async function refreshAfterMutation() {
    await loadAll();
  }

  async function revokeGrant(g: BusyGrantInfo) {
    const counterpart = g.grantor_id === user.id ? g.grantee_display_name || g.grantee_username : g.grantor_display_name || g.grantor_username;
    if (!window.confirm(`确认撤回对「${counterpart}」相关忙闲的授权？撤回后组织者侧建议与缓存将立即清除，草稿仅保留你填写的信息。`)) return;
    setRevokingId(g.id);
    try {
      const r = await api.revokeGrant(g.id);
      notify(`授权已撤回：清除建议缓存 ${r.deleted_suggestion_caches} 条；忙闲接口立即拒绝`, 'success');
      setGrants((list) => list.map((x) => (x.id === g.id ? r.grant : x)));
      setSuggestion(null);
      await loadAll();
    } catch (e) {
      notify(errorDetail(e).message || '撤回失败', 'error');
    } finally {
      setRevokingId(null);
    }
  }

  async function openFeed(ownerId: number, label: string) {
    setFeedModal({ ownerId, label });
    setFeed(null);
    setFeedLoading(true);
    try {
      setFeed(await api.busyFree(ownerId));
    } catch (e) {
      notify(errorDetail(e).message || '忙闲快照读取失败（可能未授权或已撤回）', 'error');
      setFeedModal(null);
    } finally {
      setFeedLoading(false);
    }
  }

  function openDraftModal(c: SchedCandidate) {
    if (!selected) return;
    setDraftModal({ candidate: c });
    setDraftTitle(`${selected.title.replace(/^【[^】]*】/, '').slice(0, 40)} · ${formatUtcMin(c.start_utc_min, table).slice(0, 16)} UTC`);
    setDraftCalId(calendars.find((c) => c.is_visible)?.id ?? calendars[0]?.id ?? null);
  }

  async function submitDraft() {
    if (!draftModal || !suggestion?.suggestion_id || !draftTitle.trim()) return;
    setDraftSaving(true);
    try {
      const r = await api.createSchedDraft({
        suggestion_id: suggestion.suggestion_id,
        start_utc_min: draftModal.candidate.start_utc_min,
        title: draftTitle.trim(),
        calendar_id: draftCalId ?? undefined,
        organizer_zone_id: 'FIC-ALPHA',
      });
      notify(`邀请草稿「${r.draft.title}」已生成（UTC ${fmtUtc(table, r.draft.start_utc_min)}）；尚未创建正式会议，创建前会重新核忙闲`, 'success');
      setDraftModal(null);
      await loadAll();
    } catch (e) {
      notify(errorDetail(e).message || '草稿生成失败', 'error');
    } finally {
      setDraftSaving(false);
    }
  }

  async function revalidate(d: SchedDraft) {
    setCheckingDraft(d.id);
    try {
      const r = await api.revalidateDraft(d.id);
      setReportMap((m) => ({ ...m, [d.id]: r.revalidation }));
      setDrafts((list) => list.map((x) => (x.id === d.id ? r.draft : x)));
      if (r.revalidation.ok) {
        notify('复核通过：忙闲修订一致且所选时段仍在全部确认工作窗内、不撞忙段', 'success');
      } else {
        notify('复核未通过：发现修订变化/失效区段或授权撤回，详见草稿下方明细', 'error');
      }
    } catch (e) {
      notify(errorDetail(e).message || '复核失败', 'error');
    } finally {
      setCheckingDraft(null);
    }
  }

  async function createEvent(d: SchedDraft) {
    setCreatingDraftEvent(d.id);
    try {
      const r = await api.createEventFromDraft(d.id, d.calendar_id);
      setReportMap((m) => ({ ...m, [d.id]: r.revalidation }));
      notify(`正式邀请已创建到你的日历：「${r.event.title}」UTC ${fmtUtc(table, r.event.start_utc_min)}–${fmtUtc(table, r.event.end_utc_min)}；未写入任何参与者日历`, 'success');
      await loadAll();
      onEventCreated?.();
    } catch (e) {
      const detail = errorDetail(e);
      if (detail.revalidation) setReportMap((m) => ({ ...m, [d.id]: detail.revalidation! }));
      notify(detail.message || '正式创建被拒绝', 'error');
      await loadAll();
    } finally {
      setCreatingDraftEvent(null);
    }
  }

  async function removeDraft(d: SchedDraft) {
    if (!window.confirm(`删除邀请草稿「${d.title}」？（不会创建任何会议）`)) return;
    try {
      await api.deleteSchedDraft(d.id);
      setDrafts((list) => list.filter((x) => x.id !== d.id));
      notify('草稿已删除', 'info');
    } catch (e) {
      notify(errorDetail(e).message || '删除失败', 'error');
    }
  }

  const draftCalName = (id: number | null) => calendars.find((c) => c.id === id)?.name ?? '默认日历';

  return (
    <div className="sch-planner">
      <div className="sch-head">
        <div>
          <h2>🤝 共同空闲建议</h2>
          <p className="sch-sub">
            按每人<b>源时区工作窗</b>（跨午夜拆相邻日期、偏移表转 UTC）与<b>已授权冻结忙闲</b>求交；
            候选为搜索窗起点的网格倍数，按「罚分总和 → UTC 起点」排序。罚分只按各人本地开始分钟命中区间表，不看浏览器时区。
          </p>
        </div>
        <div className="sch-head-actions">
          <button className="btn ghost sm" onClick={() => void loadAll()}>刷新</button>
          <button className="btn" onClick={() => setShowForm((v) => !v)}>{showForm ? '关闭表单' : '+ 新建排程征询'}</button>
        </div>
      </div>

      {showForm && (
        <ScheduleForm
          table={table}
          onCancel={() => setShowForm(false)}
          onCreated={(r) => {
            setShowForm(false);
            setRequests((list) => [r, ...list.filter((x) => x.id !== r.id)]);
            setSelectedId(r.id);
            void runSuggest(r.id);
          }}
          notify={notify}
        />
      )}

      <div className="sch-grid">
        <div className="sch-col-left">
          <section className="sch-card">
            <h3>排程征询（{requests.length}）</h3>
            {requests.length === 0 && <div className="sch-empty">还没有征询，点击右上角「新建排程征询」，或先看种子场景。</div>}
            <div className="sch-req-list">
              {requests.map((r) => (
                <button
                  key={r.id}
                  className={`sch-req-item ${selectedId === r.id ? 'active' : ''}`}
                  onClick={() => selectRequest(r)}
                >
                  <div className="sch-req-title">{r.title}</div>
                  <div className="sch-req-meta">
                    UTC {fmtUtc(table, r.search_start_utc_min).slice(5)} ~ {fmtUtc(table, r.search_end_utc_min).slice(5)}
                    {' · '}{r.duration_min}分/{r.grid_min}格 · {r.participants.length} 人
                    {r.seed_key?.startsWith('seed-') && <span className="sch-seed-tag">种子</span>}
                  </div>
                </button>
              ))}
            </div>
          </section>

          <section className="sch-card">
            <h3>忙闲授权（{grants.length}）</h3>
            {grants.length === 0 && <div className="sch-empty">暂无授权记录。</div>}
            <div className="sch-grant-list">
              {grants.map((g) => {
                const iAmGrantor = g.grantor_id === user.id;
                const counterpart = iAmGrantor
                  ? `${g.grantee_display_name || g.grantee_username}（被授权组织者）`
                  : `${g.grantor_display_name || g.grantor_username}（授权同事）`;
                return (
                  <div key={g.id} className="sch-grant-item">
                    <div>
                      <div className="sch-grant-who">{counterpart}</div>
                      <div className="sch-req-meta">
                        #{g.id} · {g.status === 'active' ? <span className="sch-badge ok">有效</span> : <span className="sch-badge revoked">已撤回</span>}
                      </div>
                    </div>
                    {iAmGrantor && g.status === 'active' && (
                      <button className="btn danger sm" disabled={revokingId === g.id} onClick={() => void revokeGrant(g)}>
                        {revokingId === g.id ? '…' : '撤回授权'}
                      </button>
                    )}
                  </div>
                );
              })}
            </div>
            <div className="sch-note">忙闲接口只返回冻结修订下的忙区间与覆盖范围，<b>不含标题</b>；覆盖之外为未知。撤回授权会删除建议缓存。</div>
          </section>

          <section className="sch-card">
            <h3>邀请草稿（{drafts.length}）</h3>
            {drafts.length === 0 && <div className="sch-empty">在候选上点「生成邀请草稿」后出现在这里。</div>}
            <div className="sch-draft-list">
              {drafts.map((d) => {
                const report = reportMap[d.id];
                return (
                  <div key={d.id} className={`sch-draft-item ${d.status === 'invalidated' ? 'invalid' : ''}`}>
                    <div className="sch-draft-head">
                      <div className="sch-draft-title">{d.title}</div>
                      <span className={`sch-badge ${d.status === 'created' ? 'ok' : d.status === 'invalidated' ? 'bad' : 'warn'}`}>
                        {d.status === 'created' ? '已创建会议' : d.status === 'invalidated' ? '复核失效' : '草稿'}
                      </span>
                    </div>
                    <div className="sch-req-meta">
                      UTC {fmtUtc(table, d.start_utc_min)} ~ {fmtUtc(table, d.end_utc_min)}
                      {' · '}写入日历：{draftCalName(d.calendar_id)}
                    </div>
                    <div className="sch-draft-actions">
                      <button className="btn ghost sm" disabled={checkingDraft === d.id} onClick={() => void revalidate(d)}>
                        {checkingDraft === d.id ? '复核中…' : '重新核忙闲修订'}
                      </button>
                      <button
                        className="btn sm"
                        disabled={creatingDraftEvent === d.id || d.status === 'created'}
                        onClick={() => void createEvent(d)}
                        title="服务端会再次实时复核；失效则拒绝创建"
                      >
                        {creatingDraftEvent === d.id ? '创建中…' : d.status === 'created' ? '已正式创建' : '正式创建邀请'}
                      </button>
                      <button className="btn ghost sm" onClick={() => void removeDraft(d)}>删除</button>
                    </div>
                    {report && <RevalidationView report={report} table={table} />}
                  </div>
                );
              })}
            </div>
          </section>
        </div>

        <div className="sch-col-right">
          {!selected && (
            <section className="sch-card sch-placeholder">
              <div className="sch-empty big">← 选择左侧一个排程征询查看共同空闲候选；或新建征询。<br />
                验收快捷路径：新建表单里点「载入题目 A/B 示例」，应得到起点 30 / 45 / 60。</div>
            </section>
          )}

          {selected && (
            <>
              <section className="sch-card">
                <div className="sch-detail-head">
                  <div>
                    <h3>{selected.title}</h3>
                    <div className="sch-req-meta">
                      搜索窗 UTC [{selected.search_start_utc_min}, {selected.search_end_utc_min})
                      （{fmtUtc(table, selected.search_start_utc_min)} ~ {fmtUtc(table, selected.search_end_utc_min)}）
                      {' · '}时长 <b>{selected.duration_min}</b> 分钟 · 网格 <b>{selected.grid_min}</b> 分钟 · 最多 {selected.top_n} 个
                    </div>
                  </div>
                  <div className="sch-detail-actions">
                    <label className="sch-check">
                      <input
                        type="checkbox"
                        checked={strictCoverage}
                        onChange={(e) => {
                          setStrictCoverage(e.target.checked);
                          void runSuggest(selected.id, { require_full_coverage: e.target.checked });
                        }}
                      />
                      严格要求忙闲全覆盖（覆盖外候选排除）
                    </label>
                    <button className="btn sm" disabled={suggesting} onClick={() => void runSuggest(selected.id, { require_full_coverage: strictCoverage })}>
                      {suggesting ? '枚举中…' : '重新计算建议'}
                    </button>
                  </div>
                </div>

                <div className="sch-participants">
                  {selected.participants.map((p) => (
                    <div key={p.id} className={`sch-participant ${p.work_status !== 'confirmed' ? 'pending' : ''}`}>
                      <div className="sch-p-head">
                        <b>{p.label}</b>
                        <span className="sch-zone">{p.source_zone_id}</span>
                        {p.work_status === 'confirmed'
                          ? <span className="sch-badge ok">工作窗已确认</span>
                          : <span className="sch-badge warn">资料待核</span>}
                        {p.busy_feed?.grant_status === 'active' && p.busy_feed.owner_id != null && (
                          <button className="btn ghost sm" onClick={() => void openFeed(p.busy_feed!.owner_id!, p.label)}>
                            忙闲快照 r{p.busy_feed.revision}（{p.busy_feed.interval_count} 段）
                          </button>
                        )}
                        {p.busy_feed?.grant_status === 'revoked' && <span className="sch-badge revoked">授权已撤回</span>}
                      </div>
                      <div className="sch-p-windows">
                        {p.work_windows_utc.length > 0 ? (
                          p.work_windows_utc.map((w, i) => (
                            <span key={i} className="sch-win-chip">
                              UTC [{w[0]}, {w[1]}) · {fmtUtc(table, w[0]).slice(0, 16)} → {fmtUtc(table, w[1]).slice(0, 16)}
                            </span>
                          ))
                        ) : (
                          <span className="sch-req-meta">无已确认 UTC 工作窗</span>
                        )}
                      </div>
                      {p.work_issues.length > 0 && (
                        <div className="sch-issues">
                          {p.work_issues.map((iss, i) => (
                            <div key={i} className="sch-issue">
                              ⚠ {iss.message}
                              {iss.candidates && (
                                <span className="sch-cands-inline">
                                  候选 UTC：{iss.candidates.map((c) => `${c.utc_min}(${c.local_label})`).join('；')}
                                  —— 需该人在工作区间上显式选择早/晚策略后重新提交，系统不自动拉长范围。
                                </span>
                              )}
                            </div>
                          ))}
                        </div>
                      )}
                      {p.penalty_table.length > 0 && (
                        <div className="sch-penalty">
                          罚分表（本地当日分钟）：
                          {p.penalty_table.map((t, i) => (
                            <span key={i} className="sch-tier-chip">[{minToHHMM(t.start_min)}–{minToHHMM(t.end_min)}) +{t.penalty}</span>
                          ))}
                        </div>
                      )}
                    </div>
                  ))}
                </div>
              </section>

              <section className="sch-card">
                <h3>候选建议{suggestion ? `（${suggestion.returned}/${suggestion.total_valid} 可行；扫描 ${suggestion.stats.grid_points} 网格点）` : ''}</h3>
                {suggesting && <div className="sch-empty">正在按分钟网格枚举并逐人核对工作窗/忙闲…</div>}
                {!suggesting && suggestion && suggestion.candidates.length === 0 && (
                  <div className="sch-empty">没有可行候选。请检查上方「资料待核」的工作窗端点策略，或放宽搜索窗/网格。</div>
                )}
                {!suggesting && suggestion && suggestion.candidates.length > 0 && (
                  <div className="sch-cand-list">
                    {suggestion.candidates.map((c, idx) => (
                      <div key={c.start_utc_min} className={`sch-cand ${idx === 0 ? 'top' : ''}`}>
                        <div className="sch-cand-main">
                          <div className="sch-rank">#{idx + 1}</div>
                          <div className="sch-cand-slot">
                            <div className="sch-cand-utc">
                              起点 UTC <b>{c.start_utc_min}</b>（网格 k={c.grid_index}）· {fmtUtc(table, c.start_utc_min)}
                            </div>
                            <div className="sch-cand-range">会议 [{c.start_utc_min}, {c.end_utc_min}) · {fmtUtc(table, c.start_utc_min)} ~ {fmtUtc(table, c.end_utc_min)}</div>
                          </div>
                          <div className="sch-cand-score">
                            <div className="sch-score-num">{c.penalty_total}</div>
                            <div className="sch-score-label">罚分总和</div>
                          </div>
                          {c.coverage_unknown
                            ? <span className="sch-badge warn" title="有人的忙闲覆盖范围不覆盖整场，忙态未知">覆盖外未知</span>
                            : <span className="sch-badge ok">覆盖内可核</span>}
                          <button className="btn sm" onClick={() => openDraftModal(c)}>生成邀请草稿</button>
                        </div>
                        <div className="sch-cand-people">
                          {c.persons.map((p) => (
                            <div key={p.key} className="sch-person-row">
                              <span className="sch-person-label">{p.label}</span>
                              <span className="sch-person-local">
                                当地 <b>{p.local_label ?? '—'}</b>
                                {p.offset_min != null && <span className="sch-offset">（偏移 {p.offset_min >= 0 ? '+' : ''}{p.offset_min}）</span>}
                              </span>
                              <span className={`sch-pen-chip ${p.penalty > 0 ? 'hit' : ''}`} title={p.penalty_match ? `命中罚分区间 [${p.penalty_match.start_min},${p.penalty_match.end_min})` : '未命中罚分区间'}>
                                罚 {p.penalty}{p.penalty_match ? ` @${minToHHMM(p.penalty_match.start_min)}–${minToHHMM(p.penalty_match.end_min)}` : ''}
                              </span>
                              {!p.coverage_inside && <span className="sch-badge warn sm-badge">忙闲覆盖外</span>}
                            </div>
                          ))}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </section>
            </>
          )}
        </div>
      </div>

      {draftModal && (
        <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && setDraftModal(null)}>
          <div className="modal" style={{ maxWidth: 560 }} role="dialog" aria-modal="true">
            <div className="modal-head">
              <h3>生成邀请草稿</h3>
              <button className="modal-close" onClick={() => setDraftModal(null)} aria-label="关闭">✕</button>
            </div>
            <div className="modal-body">
              <div className="resolve-note" style={{ marginTop: 0 }}>
                候选槽位：UTC <b>{draftModal.candidate.start_utc_min}</b>–{draftModal.candidate.end_utc_min}
                （{fmtUtc(table, draftModal.candidate.start_utc_min)}）。选择候选<b>只生成草稿</b>，不会写任何人的日历；
                正式创建前会重新核对忙闲冻结修订。
              </div>
              <div className="field">
                <label>邀请标题（组织者自填）</label>
                <input value={draftTitle} onChange={(e) => setDraftTitle(e.target.value)} maxLength={200} />
              </div>
              <div className="field">
                <label>创建到我的日历</label>
                <select value={draftCalId ?? ''} onChange={(e) => setDraftCalId(Number(e.target.value) || null)}>
                  {calendars.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
                </select>
              </div>
              <div className="sch-note">草稿不保存他人忙段内容；授权撤回后草稿仍保留你填写的标题与槽位，但无法再核对。</div>
            </div>
            <div className="modal-foot">
              <button className="btn ghost" onClick={() => setDraftModal(null)}>取消</button>
              <button className="btn" disabled={draftSaving || !draftTitle.trim()} onClick={() => void submitDraft()}>
                {draftSaving ? '生成中…' : '生成草稿'}
              </button>
            </div>
          </div>
        </div>
      )}

      {feedModal && (
        <div className="modal-backdrop" onMouseDown={(e) => e.target === e.currentTarget && setFeedModal(null)}>
          <div className="modal" style={{ maxWidth: 640 }} role="dialog" aria-modal="true">
            <div className="modal-head">
              <h3>已授权忙闲快照 · {feedModal.label}</h3>
              <button className="modal-close" onClick={() => setFeedModal(null)} aria-label="关闭">✕</button>
            </div>
            <div className="modal-body">
              {feedLoading && <div className="sch-empty">读取冻结修订…</div>}
              {feed && (
                <>
                  <div className="sch-req-meta" style={{ marginBottom: 10 }}>
                    修订号 <b>r{feed.revision}</b> · 覆盖范围 UTC [{feed.coverage_start_utc_min ?? 'null'}, {feed.coverage_end_utc_min ?? 'null'})
                    {feed.coverage_start_utc_min != null && `（${fmtUtc(table, feed.coverage_start_utc_min)} ~ ${fmtUtc(table, feed.coverage_end_utc_min!)}）`}
                    {' · '}返回 {feed.intervals.length} 个忙区间；<b>无标题/描述字段</b>，覆盖之外未知。
                  </div>
                  <table className="sch-feed-table">
                    <thead><tr><th>区段键</th><th>UTC 起</th><th>UTC 止</th><th>时间</th></tr></thead>
                    <tbody>
                      {feed.intervals.map((b) => (
                        <tr key={b.segment_key}>
                          <td><code>{b.segment_key}</code></td>
                          <td>{b.start_utc_min}</td>
                          <td>{b.end_utc_min}</td>
                          <td>{fmtUtc(table, b.start_utc_min).slice(5)} ~ {fmtUtc(table, b.end_utc_min).slice(5)}</td>
                        </tr>
                      ))}
                      {feed.intervals.length === 0 && <tr><td colSpan={4} className="sch-empty">冻结修订下没有忙区间</td></tr>}
                    </tbody>
                  </table>
                </>
              )}
            </div>
            <div className="modal-foot">
              <button className="btn ghost" onClick={() => setFeedModal(null)}>关闭</button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}

function RevalidationView({ report, table }: { report: RevalidationReport; table: OffsetTable }) {
  return (
    <div className={`sch-report ${report.ok ? 'ok' : 'bad'}`}>
      <div className="sch-report-head">
        {report.ok ? '✅ 最新复核通过' : '❌ 最新复核未通过'}
        {report.revision_changed_any && <span className="sch-badge warn">忙闲修订有变化</span>}
      </div>
      {report.checks.map((c) => (
        <div key={c.key} className="sch-report-check">
          <div className="sch-report-line">
            <b>{c.label}</b>
            <span className={`sch-badge ${c.state === 'ok' ? 'ok' : c.state === 'grant_revoked' ? 'revoked' : 'bad'}`}>{c.state}</span>
            <span className="sch-req-meta">
              修订 {c.baseline_revision ?? '—'} → {c.current_revision ?? '—'}
              {c.revision_changed ? '（已变化）' : '（一致）'} · 工作窗{ c.work_ok ? '✓' : '✗'}
            </span>
          </div>
          {c.message && <div className="sch-report-msg">{c.message}</div>}
          {c.overlapping_segments.length > 0 && (
            <div className="sch-seg-list">
              {c.overlapping_segments.map((s) => (
                <span key={s.segment_key} className="sch-seg-chip">
                  区段 <code>{s.segment_key}</code> UTC [{s.start_utc_min}, {s.end_utc_min})
                  （{formatUtcMin(s.start_utc_min, table).slice(0, 16)}）
                </span>
              ))}
            </div>
          )}
        </div>
      ))}
    </div>
  );
}
