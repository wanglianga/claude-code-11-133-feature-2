"""共同空闲建议 —— 纯领域引擎（不依赖 ORM / FastAPI，可独立单测）。

坐标与约定与 ``tzengine`` 完全一致：UTC 整数分钟（自偏移表 epoch 起算）、
区间一律左闭右开 ``[start, end)``、端点相接（``end == next.start``）不算交叠。

题目规则落点
------------
1. 每人提供源时区 ``source_zone_id`` 与本地工作区间（日期 + 当日分钟）；
   同一日期内 ``end_min <= start_min`` 视为跨午夜，拆到相邻日期
   （``[start_min,1440)`` 当日 + ``[0,end_min)`` 次日），再经父任务偏移表
   反解为 UTC。
2. 工作窗端点反解：0 解（跳变空缺）→ 该工作窗 ``pending_verification``
   （资料待核）；2 解（回拨重复）且本人未给明确早/晚策略 → 同样待核；
   给了策略才取所选实际 UTC，**绝不取两解并集、不自动拉长可工作范围**。
3. 候选起点 = 相对搜索窗起点的网格倍数 ``search_start + k*grid``；
   整场 ``[s, s+duration)`` 必须完整落在该人某一段**已确认**工作窗内，
   且不与任何忙区间半开相交；端点相接允许。
4. 罚分由候选人在**该人源时区**的本地开始「当日分钟」命中罚分区间表得到，
   不使用浏览器时区、也不使用组织者显示时区。
5. 排序键固定为 ``(罚分总和, UTC 起点)`` 升序，取前 ``top_n``。
6. 忙闲数据带冻结修订与覆盖范围；覆盖之外只标记 ``coverage_unknown``，
   绝不当作「确认空闲」。
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

from . import tzengine as tz

MINUTES_PER_DAY = tz.MINUTES_PER_DAY


class SchedulingError(ValueError):
    """排程输入不合法（路由层翻译为 4xx）。"""


# ---------------------------------------------------------------------------
# 罚分区间表
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class PenaltyTier:
    start_min: int  # 含，[0,1440)
    end_min: int    # 不含，(0,1440]
    penalty: int

    def contains(self, minute_of_day: int) -> bool:
        return self.start_min <= minute_of_day < self.end_min

    def to_dict(self) -> dict[str, Any]:
        return {"start_min": self.start_min, "end_min": self.end_min, "penalty": self.penalty}


def parse_penalty_table(raw: list[dict[str, Any]] | None) -> list[PenaltyTier]:
    """校验罚分表：整数、范围合法、区间正长、互不重叠（按起点排序）。"""
    tiers: list[PenaltyTier] = []
    for i, item in enumerate(raw or []):
        try:
            sm = int(item["start_min"])
            em = int(item["end_min"])
            pen = int(item["penalty"])
        except (KeyError, TypeError, ValueError) as exc:
            raise SchedulingError(f"罚分表第 {i + 1} 段字段非法: {item!r}") from exc
        if not (0 <= sm < MINUTES_PER_DAY and 1 <= em <= MINUTES_PER_DAY and sm < em):
            raise SchedulingError(
                f"罚分表第 {i + 1} 段区间非法: [{sm},{em})，需 0<=start<end<=1440"
            )
        if pen < 0:
            raise SchedulingError(f"罚分表第 {i + 1} 段罚分为负: {pen}")
        tiers.append(PenaltyTier(sm, em, pen))
    tiers.sort(key=lambda t: t.start_min)
    for a, b in zip(tiers, tiers[1:]):
        if b.start_min < a.end_min:
            raise SchedulingError(
                f"罚分区间重叠: [{a.start_min},{a.end_min}) 与 [{b.start_min},{b.end_min})"
            )
    return tiers


def penalty_for_minute(
    tiers: list[PenaltyTier], minute_of_day: int
) -> tuple[int, dict[str, Any] | None]:
    """返回 (罚分, 命中区间描述)；未命中任何区间罚分为 0 且 match=None。"""
    for tier in tiers:
        if tier.contains(minute_of_day):
            return tier.penalty, tier.to_dict()
    return 0, None


# ---------------------------------------------------------------------------
# 本地工作区间 -> 已确认 UTC 工作窗
# ---------------------------------------------------------------------------

def _next_date(date_str: str) -> str:
    from datetime import timedelta

    return (tz.date.fromisoformat(date_str) + timedelta(days=1)).isoformat()


def normalize_work_interval(spec: dict[str, Any]) -> dict[str, Any]:
    """把一个本地工作区间规范为带显式起止日期的形式，并给出跨午夜拆分。

    返回 ``{start_date, start_min, end_date, end_min, crosses_midnight, pieces}``。
    规则：未给 end_date 时，若 ``end_min < start_min`` 视为跨午夜（终点在次日）；
    ``end_min == start_min`` 视为零长区间（非法）。
    """
    try:
        sd = str(spec["start_date"])
        sm = int(spec["start_min"])
        em = int(spec["end_min"])
    except (KeyError, TypeError, ValueError) as exc:
        raise SchedulingError(f"工作区间字段非法: {spec!r}") from exc
    try:
        tz.date.fromisoformat(sd)
    except ValueError as exc:
        raise SchedulingError(f"非法工作日期 {sd}") from exc
    if not (0 <= sm < MINUTES_PER_DAY and 0 <= em < MINUTES_PER_DAY):
        raise SchedulingError("工作当日分钟必须在 [0,1440)")

    ed_raw = spec.get("end_date")
    crosses = False
    if ed_raw:
        ed = str(ed_raw)
        try:
            tz.date.fromisoformat(ed)
        except ValueError as exc:
            raise SchedulingError(f"非法工作结束日期 {ed}") from exc
    else:
        ed = sd
        if em < sm:
            ed = _next_date(sd)
            crosses = True
        elif em == sm:
            raise SchedulingError("工作区间起止当日分钟相同且未给结束日期，视为零长区间")

    # 跨午夜拆分（仅用于向调用方展示「拆到相邻日期」的本地片段；UTC 约束以
    # 两个带日期端点反解出的连续 UTC 区间为准）。
    pieces: list[dict[str, Any]] = []
    if ed != sd:
        pieces.append({"date": sd, "start_min": sm, "end_min": MINUTES_PER_DAY})
        pieces.append({"date": ed, "start_min": 0, "end_min": em})
        crosses = True
    else:
        pieces.append({"date": sd, "start_min": sm, "end_min": em})
    return {
        "start_date": sd,
        "start_min": sm,
        "end_date": ed,
        "end_min": em,
        "crosses_midnight": crosses,
        "pieces": pieces,
        "start_choice": spec.get("start_choice"),
        "end_choice": spec.get("end_choice"),
    }


def _resolve_endpoint(
    table: dict[str, Any], zone: tz.Zone, date_str: str, minute: int, choice: Any, endpoint: str
) -> tuple[tz.LocalCandidate | None, dict[str, Any] | None]:
    """反解单个工作窗端点。返回 (候选或 None, 问题字典或 None)。"""
    local_min = tz.local_min_from_date_time(date_str, minute)
    candidates = tz.resolve_local(zone, local_min)
    if not candidates:
        return None, {
            "code": "ENDPOINT_NONEXISTENT",
            "endpoint": endpoint,
            "date": date_str,
            "minute_of_day": minute,
            "local_min": local_min,
            "message": f"{endpoint} 端本地 {date_str} {minute // 60:02d}:{minute % 60:02d} "
                       "在偏移表中零解（跳变空缺），工作窗资料待核",
        }
    if choice is None and len(candidates) >= 2:
        return None, {
            "code": "ENDPOINT_AMBIGUOUS",
            "endpoint": endpoint,
            "date": date_str,
            "minute_of_day": minute,
            "local_min": local_min,
            "message": f"{endpoint} 端本地 {date_str} {minute // 60:02d}:{minute % 60:02d} "
                       f"有 {len(candidates)} 个 UTC 解，需本人明确早一次/晚一次策略",
            "candidates": [c.to_dict() for c in candidates],
        }
    try:
        chosen = tz.choose_candidate(candidates, choice, zone.id, local_min)
    except tz.TzError as exc:
        raise SchedulingError(f"{endpoint} 端策略选择无效: {exc}") from exc
    return chosen, None


def resolve_work_interval(
    table: dict[str, Any], zone: tz.Zone, spec: dict[str, Any]
) -> dict[str, Any]:
    """解析一个工作区间为 UTC 窗。

    返回::

        {"status": "confirmed"|"pending_verification",
         "window_utc": [s,e] | None,
         "utc_pieces": [[s,e], ...],   # 按偏移段切出的 UTC 几何段
         "normalized": {...}, "issues": [...]}
    """
    norm = normalize_work_interval(spec)
    issues: list[dict[str, Any]] = []
    sc, si = _resolve_endpoint(
        table, zone, norm["start_date"], norm["start_min"], norm["start_choice"], "start"
    )
    ec, ei = _resolve_endpoint(
        table, zone, norm["end_date"], norm["end_min"], norm["end_choice"], "end"
    )
    if si:
        issues.append(si)
    if ei:
        issues.append(ei)
    if issues or sc is None or ec is None:
        return {
            "status": "pending_verification",
            "window_utc": None,
            "utc_pieces": [],
            "normalized": norm,
            "issues": issues,
        }
    if ec.utc_min <= sc.utc_min:
        raise SchedulingError(
            f"工作区间终点 UTC {ec.utc_min} 不晚于起点 UTC {sc.utc_min}（"
            f"{norm['start_date']} {norm['start_min']} -> {norm['end_date']} {norm['end_min']}）"
        )
    window = [sc.utc_min, ec.utc_min]
    # 按偏移段把连续 UTC 窗切成几何段（跨偏移跳变时一段 UTC 对应不同偏移）。
    pieces: list[list[int]] = []
    for seg in zone.segments:
        us = max(sc.utc_min, seg.start_utc_min)
        ue = min(ec.utc_min, seg.end_utc_min)
        if us < ue:
            pieces.append([us, ue])
    pieces.sort()
    return {
        "status": "confirmed",
        "window_utc": window,
        "utc_pieces": pieces,
        "normalized": norm,
        "issues": [],
        "start_candidate": sc.to_dict(),
        "end_candidate": ec.to_dict(),
    }


def merge_windows(windows: list[tuple[int, int] | list[int]]) -> list[tuple[int, int]]:
    """合并相交或端点相接的半开 UTC 窗（相接可复用/视为连续可用）。"""
    ordered = sorted((int(s), int(e)) for s, e in windows if e > s)
    merged: list[tuple[int, int]] = []
    for s, e in ordered:
        if merged and s <= merged[-1][1]:
            if e > merged[-1][1]:
                merged[-1] = (merged[-1][0], e)
        else:
            merged.append((s, e))
    return merged


# ---------------------------------------------------------------------------
# 候选枚举 / 排名
# ---------------------------------------------------------------------------

@dataclass
class PersonInput:
    """枚举所需的单人视图（由服务层从 ORM + 冻结忙闲快照装配）。"""

    key: str
    label: str
    zone: tz.Zone
    windows: list[tuple[int, int]]
    penalty_tiers: list[PenaltyTier]
    busy: list[tuple[str, int, int]] = ()  # (segment_key, start_utc, end_utc)
    coverage: tuple[int, int] | None = None

    @classmethod
    def from_dict(cls, table: dict[str, Any], d: dict[str, Any]) -> "PersonInput":
        zone = tz.get_zone(table, d["source_zone_id"])
        return cls(
            key=str(d.get("key") or d.get("participant_id") or d["label"]),
            label=str(d["label"]),
            zone=zone,
            windows=[(int(w[0]), int(w[1])) for w in d.get("windows_utc", [])],
            penalty_tiers=parse_penalty_table(d.get("penalty_table", [])),
            busy=[(str(b["segment_key"]), int(b["start_utc_min"]), int(b["end_utc_min"]))
                  for b in d.get("busy_intervals", [])],
            coverage=(
                (int(d["coverage_start_utc_min"]), int(d["coverage_end_utc_min"]))
                if d.get("coverage_start_utc_min") is not None
                and d.get("coverage_end_utc_min") is not None
                else None
            ),
        )


def _local_start_info(zone: tz.Zone, utc_start: int) -> dict[str, Any]:
    try:
        return tz.utc_to_local(zone, utc_start)
    except tz.OutOfCoverage:
        return {
            "utc_min": utc_start,
            "offset_min": None,
            "local_min": None,
            "date": None,
            "minute_of_day": None,
            "local_label": None,
        }


def enumerate_candidates(
    *,
    search_start_utc: int,
    search_end_utc: int,
    duration_min: int,
    grid_min: int,
    persons: list[PersonInput],
    top_n: int = 10,
    require_full_coverage: bool = False,
) -> dict[str, Any]:
    """按分钟网格枚举全部起点并逐项核对，排序后取前 ``top_n``。

    候选起点 ``s = search_start + k*grid``，且要求整场落在有限搜索窗内
    （``s + duration <= search_end``）。返回候选与统计/拒绝计数，便于验证
    与诊断（长空窗逐点核对的代价由网格点数决定，一周 15 分钟网格仅 672 点）。
    """
    if not isinstance(duration_min, int) or isinstance(duration_min, bool) or duration_min <= 0:
        raise SchedulingError("duration_min 必须是正整数")
    if not isinstance(grid_min, int) or isinstance(grid_min, bool) or grid_min <= 0:
        raise SchedulingError("grid_min 必须是正整数")
    if search_end_utc <= search_start_utc:
        raise SchedulingError("搜索窗终点必须严格晚于起点")
    if top_n < 1:
        raise SchedulingError("top_n 必须 >= 1")
    if not persons:
        raise SchedulingError("至少需要一位参与者")

    candidates: list[dict[str, Any]] = []
    stats = {
        "grid_points": 0,
        "rejected_outside_work": 0,
        "rejected_busy": 0,
        "rejected_coverage_strict": 0,
        "coverage_unknown_candidates": 0,
    }

    k = 0
    while True:
        s = search_start_utc + k * grid_min
        if s + duration_min > search_end_utc:
            break
        stats["grid_points"] += 1
        meeting_end = s + duration_min

        person_details: list[dict[str, Any]] = []
        work_ok = True
        busy_ok = True
        coverage_strict_ok = True
        coverage_unknown = False

        for p in persons:
            # 1) 整场必须完整落在该人某一段已确认工作窗内（不可跨两段不相连窗）
            work_hit = next(
                (w for w in p.windows if w[0] <= s and meeting_end <= w[1]), None
            )
            if work_hit is None:
                work_ok = False

            # 2) 不与任何忙区间半开相交（端点相接允许）
            busy_hits = [
                {
                    "segment_key": key,
                    "start_utc_min": bs,
                    "end_utc_min": be,
                }
                for key, bs, be in p.busy
                if tz.intervals_overlap_utc(s, meeting_end, bs, be)
            ]
            if busy_hits:
                busy_ok = False

            # 3) 忙闲覆盖范围：整场需在覆盖内才能断言「无忙」；否则只标未知
            cov_inside = True
            if p.coverage is not None:
                cs, ce = p.coverage
                if not (cs <= s and meeting_end <= ce):
                    cov_inside = False
                    coverage_unknown = True
                    if require_full_coverage:
                        coverage_strict_ok = False

            # 4) 罚分按该人源时区的本地开始当日分钟命中区间表
            loc = _local_start_info(p.zone, s)
            minute_of_day = loc["minute_of_day"]
            penalty, match = (
                penalty_for_minute(p.penalty_tiers, minute_of_day)
                if minute_of_day is not None
                else (0, None)
            )
            person_details.append(
                {
                    "key": p.key,
                    "label": p.label,
                    "source_zone_id": p.zone.id,
                    "utc_start_min": s,
                    "local_date": loc["date"],
                    "local_minute_of_day": minute_of_day,
                    "local_label": loc["local_label"],
                    "offset_min": loc["offset_min"],
                    "penalty": penalty,
                    "penalty_match": match,
                    "work_window_hit_utc": list(work_hit) if work_hit else None,
                    "busy_overlaps": busy_hits,
                    "coverage_inside": cov_inside,
                }
            )

        if not work_ok:
            stats["rejected_outside_work"] += 1
            k += 1
            continue
        if not busy_ok:
            stats["rejected_busy"] += 1
            k += 1
            continue
        if not coverage_strict_ok:
            stats["rejected_coverage_strict"] += 1
            k += 1
            continue

        total_penalty = sum(d["penalty"] for d in person_details)
        if coverage_unknown:
            stats["coverage_unknown_candidates"] += 1
        candidates.append(
            {
                "start_utc_min": s,
                "end_utc_min": meeting_end,
                "grid_index": k,
                "penalty_total": total_penalty,
                "coverage_unknown": coverage_unknown,
                "persons": person_details,
            }
        )
        k += 1

    candidates.sort(key=lambda c: (c["penalty_total"], c["start_utc_min"]))
    return {
        "candidates": candidates[:top_n],
        "total_valid": len(candidates),
        "returned": len(candidates[:top_n]),
        "stats": stats,
        "sort": ["penalty_total_asc", "start_utc_min_asc"],
    }


# ---------------------------------------------------------------------------
# 提交前重新核忙闲修订
# ---------------------------------------------------------------------------

def check_slot(
    *,
    start_utc: int,
    end_utc: int,
    person_checks: list[dict[str, Any]],
) -> dict[str, Any]:
    """对已选候选做一次最新核对。

    ``person_checks`` 每项由服务层装配::

        {key, label, source_zone_id, grant_status: "active"|"revoked"|"none",
         baseline_revision, current_revision, snapshot_hash_baseline,
         snapshot_hash_current, windows_utc, busy_intervals, coverage}

    返回逐人核对结果与总判定；失效区段带稳定 segment_key 与 UTC 区间，
    供前端展示「哪位哪个区段失效」。
    """
    checks: list[dict[str, Any]] = []
    all_ok = True
    revision_changed_any = False

    for pc in person_checks:
        grant_status = pc.get("grant_status", "none")
        baseline_rev = pc.get("baseline_revision")
        current_rev = pc.get("current_revision")
        rev_changed = baseline_rev is not None and current_rev is not None and baseline_rev != current_rev
        hash_changed = pc.get("snapshot_hash_baseline") != pc.get("snapshot_hash_current")
        if rev_changed or hash_changed:
            revision_changed_any = True

        chk: dict[str, Any] = {
            "key": pc.get("key"),
            "label": pc.get("label"),
            "source_zone_id": pc.get("source_zone_id"),
            "grant_status": grant_status,
            "baseline_revision": baseline_rev,
            "current_revision": current_rev,
            "revision_changed": bool(rev_changed or hash_changed),
            "work_ok": False,
            "overlapping_segments": [],
            "coverage_ok": True,
            "state": "ok",
        }

        if grant_status == "revoked":
            chk["state"] = "grant_revoked"
            chk["message"] = "该同事已撤回忙闲授权，无法重新核对，建议取消此候选"
            all_ok = False
            checks.append(chk)
            continue

        windows = [tuple(w) for w in pc.get("windows_utc", [])]
        work_hit = next((w for w in windows if w[0] <= start_utc and end_utc <= w[1]), None)
        chk["work_ok"] = work_hit is not None
        if work_hit is None:
            chk["state"] = "work_window_changed"
            chk["message"] = "所选时段不再落在该人已确认工作窗内（工作窗资料可能已更新）"

        overlaps = [
            {
                "segment_key": b["segment_key"],
                "start_utc_min": int(b["start_utc_min"]),
                "end_utc_min": int(b["end_utc_min"]),
            }
            for b in pc.get("busy_intervals", [])
            if tz.intervals_overlap_utc(start_utc, end_utc,
                                        int(b["start_utc_min"]), int(b["end_utc_min"]))
        ]
        chk["overlapping_segments"] = overlaps
        if overlaps and chk["state"] == "ok":
            chk["state"] = "busy_segment_conflict"
            keys = "、".join(
                f"{seg['segment_key']} UTC[{seg['start_utc_min']},{seg['end_utc_min']})"
                for seg in overlaps
            )
            chk["message"] = f"新增/变更忙段与会议冲突：{keys}"

        cov = pc.get("coverage")
        if cov is not None:
            cs, ce = cov
            if not (cs <= start_utc and end_utc <= ce):
                chk["coverage_ok"] = False

        if not chk["work_ok"] or overlaps:
            all_ok = False
        checks.append(chk)

    return {
        "ok": all_ok,
        "start_utc_min": start_utc,
        "end_utc_min": end_utc,
        "revision_changed_any": revision_changed_any,
        "checks": checks,
    }


def snapshot_hash(intervals: list[dict[str, Any]]) -> str:
    """忙区间集合的稳定哈希（用于检测冻结修订下的内容变化）。"""
    canon = json.dumps(
        sorted(
            (
                {"segment_key": b["segment_key"],
                 "start_utc_min": int(b["start_utc_min"]),
                 "end_utc_min": int(b["end_utc_min"])}
                for b in intervals
            ),
            key=lambda x: (x["start_utc_min"], x["end_utc_min"], x["segment_key"]),
        ),
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()[:16]
