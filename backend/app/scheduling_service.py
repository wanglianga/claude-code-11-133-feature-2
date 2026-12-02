"""共同空闲建议的数据库编排与序列化：授权、冻结忙闲快照、建议缓存、邀请草稿。

隐私边界
--------
* ``busy_blocks`` 表与忙闲接口只含稳定区段键 + UTC 区间 + 覆盖范围 + 修订号，
  结构上没有标题/描述字段；
* 建议结果缓存（``sched_suggestions``）保存计算时的冻结快照，授权撤回时整行删除；
* 邀请草稿（``sched_drafts``）只保存组织者自填标题/描述与所选槽位，
  基线仅留修订号与区间哈希，不落任何他人忙段内容。
"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from . import scheduling as engine
from . import tzengine as tz
from .calendar_service import ApiError, event_dict, get_owned_calendar
from .models import (
    BusyBlock,
    BusyGrant,
    BusyState,
    Calendar,
    Event,
    SchedDraft,
    SchedParticipant,
    SchedRequest,
    SchedSuggestion,
    User,
    new_uid,
)
from .schemas import DraftCreate, DraftCreateEvent, GrantCreate, SchedRequestCreate, SchedSuggestBody


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# 序列化
# ---------------------------------------------------------------------------

def grant_dict(g: BusyGrant, grantor: User | None = None, grantee: User | None = None) -> dict[str, Any]:
    return {
        "id": g.id,
        "grantor_id": g.grantor_id,
        "grantee_id": g.grantee_id,
        "grantor_username": grantor.username if grantor else None,
        "grantor_display_name": grantor.display_name if grantor else None,
        "grantee_username": grantee.username if grantee else None,
        "grantee_display_name": grantee.display_name if grantee else None,
        "status": g.status,
        "created_at": g.created_at.isoformat() if g.created_at else None,
        "revoked_at": g.revoked_at.isoformat() if g.revoked_at else None,
        "seed_key": g.seed_key,
    }


def busy_block_dict(b: BusyBlock) -> dict[str, Any]:
    return {
        "segment_key": b.segment_key,
        "start_utc_min": b.start_utc_min,
        "end_utc_min": b.end_utc_min,
    }


def busy_state_summary(db: Session, owner_id: int) -> dict[str, Any]:
    state = db.get(BusyState, owner_id)
    total = db.query(BusyBlock.id).filter(BusyBlock.owner_id == owner_id).count()
    return {
        "owner_id": owner_id,
        "revision": state.revision if state else 0,
        "coverage_start_utc_min": state.coverage_start_utc_min if state else None,
        "coverage_end_utc_min": state.coverage_end_utc_min if state else None,
        "interval_count": total,
    }


def participant_dict(db: Session, p: SchedParticipant) -> dict[str, Any]:
    busy_summary = None
    grant = db.get(BusyGrant, p.grant_id) if p.grant_id is not None else None
    if grant is not None:
        busy_summary = {
            "grant_id": grant.id,
            "grant_status": grant.status,
            "owner_id": grant.grantor_id,
            **{k: v for k, v in busy_state_summary(db, grant.grantor_id).items() if k != "owner_id"},
        }
    elif p.user_id is not None:
        busy_summary = {"grant_id": None, "grant_status": "no_grant", "owner_id": p.user_id}
    return {
        "id": p.id,
        "client_key": p.client_key,
        "user_id": p.user_id,
        "grant_id": p.grant_id,
        "label": p.label,
        "source_zone_id": p.source_zone_id,
        "work_intervals": json.loads(p.work_spec_json),
        "penalty_table": json.loads(p.penalty_table_json),
        "work_status": p.work_status,
        "work_windows_utc": json.loads(p.work_windows_json),
        "work_issues": json.loads(p.work_issues_json),
        "busy_feed": busy_summary,
        "created_at": p.created_at.isoformat() if p.created_at else None,
    }


def request_dict(db: Session, req: SchedRequest) -> dict[str, Any]:
    return {
        "id": req.id,
        "seed_key": req.seed_key,
        "title": req.title,
        "organizer_id": req.organizer_id,
        "search_start_utc_min": req.search_start_utc_min,
        "search_end_utc_min": req.search_end_utc_min,
        "duration_min": req.duration_min,
        "grid_min": req.grid_min,
        "top_n": req.top_n,
        "require_full_coverage": req.require_full_coverage,
        "created_at": req.created_at.isoformat() if req.created_at else None,
        "updated_at": req.updated_at.isoformat() if req.updated_at else None,
        "participants": [participant_dict(db, p) for p in req.participants],
    }


def draft_dict(d: SchedDraft) -> dict[str, Any]:
    return {
        "id": d.id,
        "request_id": d.request_id,
        "suggestion_id": d.suggestion_id,
        "organizer_id": d.organizer_id,
        "calendar_id": d.calendar_id,
        "title": d.title,
        "description": d.description or "",
        "organizer_zone_id": d.organizer_zone_id,
        "start_utc_min": d.start_utc_min,
        "end_utc_min": d.end_utc_min,
        "duration_min": d.end_utc_min - d.start_utc_min,
        "status": d.status,
        "event_uid": d.event_uid,
        "last_check": json.loads(d.last_check_json) if d.last_check_json else None,
        "created_at": d.created_at.isoformat() if d.created_at else None,
        "updated_at": d.updated_at.isoformat() if d.updated_at else None,
    }


# ---------------------------------------------------------------------------
# 授权与忙闲数据
# ---------------------------------------------------------------------------

def get_owned_request(db: Session, user: User, request_id: int) -> SchedRequest:
    req = db.get(SchedRequest, request_id)
    if req is None or req.organizer_id != user.id:
        raise ApiError(404, "SCHED_REQUEST_NOT_FOUND", f"排程征询 {request_id} 不存在或不属于当前账号")
    return req


def get_owned_draft(db: Session, user: User, draft_id: int) -> SchedDraft:
    d = db.get(SchedDraft, draft_id)
    if d is None or d.organizer_id != user.id:
        raise ApiError(404, "SCHED_DRAFT_NOT_FOUND", f"邀请草稿 {draft_id} 不存在或不属于当前账号")
    return d


def create_grant(db: Session, grantor: User, body: GrantCreate) -> BusyGrant:
    if body.grantee_id is not None:
        grantee = db.get(User, body.grantee_id)
    elif body.grantee_username:
        grantee = db.scalar(select(User).where(User.username == body.grantee_username))
    else:
        raise ApiError(422, "GRANTEE_REQUIRED", "必须提供 grantee_username 或 grantee_id")
    if grantee is None:
        raise ApiError(404, "GRANTEE_NOT_FOUND", f"被授权账号不存在: {body.grantee_username or body.grantee_id}")
    if grantee.id == grantor.id:
        raise ApiError(422, "GRANT_SELF_FORBIDDEN", "不能对自己发起忙闲授权")
    existing = db.scalar(
        select(BusyGrant).where(
            BusyGrant.grantor_id == grantor.id,
            BusyGrant.grantee_id == grantee.id,
            BusyGrant.status == "active",
        )
    )
    if existing is not None:
        return existing
    g = BusyGrant(grantor_id=grantor.id, grantee_id=grantee.id, status="active")
    db.add(g)
    db.commit()
    db.refresh(g)
    return g


def list_grants(db: Session, user: User) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(BusyGrant)
        .where((BusyGrant.grantor_id == user.id) | (BusyGrant.grantee_id == user.id))
        .order_by(BusyGrant.id.desc())
    ).all()
    out = []
    for g in rows:
        out.append(
            grant_dict(
                g,
                db.get(User, g.grantor_id),
                db.get(User, g.grantee_id),
            )
        )
    return out


def revoke_grant(db: Session, user: User, grant_id: int) -> dict[str, Any]:
    g = db.get(BusyGrant, grant_id)
    if g is None:
        raise ApiError(404, "GRANT_NOT_FOUND", f"授权 {grant_id} 不存在")
    if g.grantor_id != user.id:
        raise ApiError(403, "NOT_GRANTOR", "只有忙闲授权的授权人本人可以撤回该授权")
    if g.status == "active":
        g.status = "revoked"
        g.revoked_at = _utcnow()
        # 取消该授权参与的所有征询的建议缓存（「授权撤回后取消建议及缓存」）。
        request_ids = select(SchedParticipant.request_id).where(SchedParticipant.grant_id == g.id)
        deleted = db.execute(
            delete(SchedSuggestion).where(SchedSuggestion.request_id.in_(request_ids))
        ).rowcount
        db.commit()
        return {"ok": True, "grant": grant_dict(g), "deleted_suggestion_caches": int(deleted or 0)}
    return {"ok": True, "grant": grant_dict(g), "deleted_suggestion_caches": 0, "idempotent": True}


def ensure_busy_state(db: Session, owner_id: int) -> BusyState:
    state = db.get(BusyState, owner_id)
    if state is None:
        state = BusyState(owner_id=owner_id, revision=0)
        db.add(state)
        db.flush()
    return state


def busy_free_feed(db: Session, viewer: User, owner_id: int) -> dict[str, Any]:
    """已授权忙闲接口：冻结修订下的忙区间 + 覆盖范围；绝不返回标题。"""
    owner = db.get(User, owner_id)
    if owner is None:
        raise ApiError(404, "USER_NOT_FOUND", f"账号 {owner_id} 不存在")
    if owner.id != viewer.id:
        grant = db.scalar(
            select(BusyGrant).where(
                BusyGrant.grantor_id == owner.id,
                BusyGrant.grantee_id == viewer.id,
                BusyGrant.status == "active",
            )
        )
        if grant is None:
            raise ApiError(
                403,
                "BUSY_FORBIDDEN",
                "没有该同事的有效忙闲授权（授权不存在或已撤回）；覆盖之外/未授权一律未知",
            )
    state = db.get(BusyState, owner.id)
    blocks = db.scalars(
        select(BusyBlock).where(BusyBlock.owner_id == owner.id).order_by(
            BusyBlock.start_utc_min, BusyBlock.id
        )
    ).all()
    return {
        "owner": {"id": owner.id, "username": owner.username, "display_name": owner.display_name},
        "revision": state.revision if state else 0,
        "coverage_start_utc_min": state.coverage_start_utc_min if state else None,
        "coverage_end_utc_min": state.coverage_end_utc_min if state else None,
        "intervals": [busy_block_dict(b) for b in blocks],
        "field_policy": "only_interval_and_coverage; no title; outside coverage is unknown",
    }


def list_busy_blocks(db: Session, owner: User) -> dict[str, Any]:
    state = db.get(BusyState, owner.id)
    blocks = db.scalars(
        select(BusyBlock).where(BusyBlock.owner_id == owner.id).order_by(
            BusyBlock.start_utc_min, BusyBlock.id
        )
    ).all()
    return {
        "owner_id": owner.id,
        "revision": state.revision if state else 0,
        "coverage_start_utc_min": state.coverage_start_utc_min if state else None,
        "coverage_end_utc_min": state.coverage_end_utc_min if state else None,
        "blocks": [busy_block_dict(b) for b in blocks],
    }


def add_busy_block(db: Session, owner: User, body: Any) -> dict[str, Any]:
    if body.end_utc_min <= body.start_utc_min:
        raise ApiError(422, "BUSY_INTERVAL_INVALID", "忙区间必须满足 end_utc_min > start_utc_min")
    key = body.segment_key or f"bb-{new_uid()[:24]}"
    if db.scalar(select(BusyBlock).where(BusyBlock.segment_key == key)) is not None:
        raise ApiError(409, "BUSY_SEGMENT_EXISTS", f"忙区段键 {key} 已存在")
    state = ensure_busy_state(db, owner.id)
    block = BusyBlock(
        owner_id=owner.id,
        segment_key=key,
        start_utc_min=body.start_utc_min,
        end_utc_min=body.end_utc_min,
    )
    db.add(block)
    state.revision += 1
    state.updated_at = _utcnow()
    db.commit()
    db.refresh(block)
    db.refresh(state)
    return {"block": busy_block_dict(block), "revision": state.revision}


def delete_busy_block(db: Session, owner: User, segment_key: str) -> dict[str, Any]:
    block = db.scalar(select(BusyBlock).where(BusyBlock.segment_key == segment_key))
    if block is None or block.owner_id != owner.id:
        raise ApiError(404, "BUSY_SEGMENT_NOT_FOUND", f"忙区段 {segment_key} 不存在或不属于当前账号")
    db.delete(block)
    state = ensure_busy_state(db, owner.id)
    state.revision += 1
    state.updated_at = _utcnow()
    db.commit()
    return {"ok": True, "segment_key": segment_key, "revision": state.revision}


def update_busy_coverage(db: Session, owner: User, body: Any) -> dict[str, Any]:
    cs, ce = body.coverage_start_utc_min, body.coverage_end_utc_min
    if (cs is None) != (ce is None):
        raise ApiError(422, "COVERAGE_INVALID", "覆盖范围必须同时给出起止或同时为 null")
    if cs is not None and ce is not None and ce <= cs:
        raise ApiError(422, "COVERAGE_INVALID", "覆盖范围终点必须严格晚于起点")
    state = ensure_busy_state(db, owner.id)
    state.coverage_start_utc_min = cs
    state.coverage_end_utc_min = ce
    state.revision += 1
    state.updated_at = _utcnow()
    db.commit()
    db.refresh(state)
    return {
        "coverage_start_utc_min": state.coverage_start_utc_min,
        "coverage_end_utc_min": state.coverage_end_utc_min,
        "revision": state.revision,
    }


# ---------------------------------------------------------------------------
# 排程征询与建议
# ---------------------------------------------------------------------------

def _load_table_and_zone(table: dict[str, Any], zone_id: str) -> tz.Zone:
    try:
        return tz.get_zone(table, zone_id)
    except tz.UnknownZone as exc:
        raise ApiError(400, "UNKNOWN_ZONE", str(exc)) from exc


def _resolve_participant_grant(
    db: Session, organizer: User, p: SchedParticipant
) -> tuple[BusyGrant | None, User | None]:
    """返回 (有效/已撤回的授权行或 None, 授权所有者用户或 None)。"""
    grant: BusyGrant | None = None
    if p.grant_id is not None:
        grant = db.get(BusyGrant, p.grant_id)
        if grant is None or grant.grantee_id != organizer.id:
            raise ApiError(404, "GRANT_NOT_FOUND", f"参与者 {p.label} 引用的授权不存在")
        if p.user_id is not None and grant.grantor_id != p.user_id:
            raise ApiError(
                400,
                "GRANT_PARTICIPANT_MISMATCH",
                f"参与者 {p.label} 的授权授权人与账号不一致",
            )
    elif p.user_id is not None:
        grant = db.scalar(
            select(BusyGrant).where(
                BusyGrant.grantor_id == p.user_id,
                BusyGrant.grantee_id == organizer.id,
            ).order_by(BusyGrant.id.desc())
        )
    owner = db.get(User, grant.grantor_id) if grant is not None else (
        db.get(User, p.user_id) if p.user_id is not None else None
    )
    return grant, owner


def _resolve_work_for_participant(
    table: dict[str, Any], p: SchedParticipant
) -> tuple[list[tuple[int, int]], list[dict[str, Any]], str]:
    zone = _load_table_and_zone(table, p.source_zone_id)
    specs = json.loads(p.work_spec_json)
    windows: list[tuple[int, int]] = []
    issues: list[dict[str, Any]] = []
    any_pending = False
    for spec in specs:
        try:
            resolved = engine.resolve_work_interval(table, zone, spec)
        except engine.SchedulingError as exc:
            raise ApiError(422, "INVALID_WORK_INTERVAL", str(exc)) from exc
        if resolved["status"] == "pending_verification":
            any_pending = True
            issues.extend(resolved["issues"])
        else:
            windows.append(tuple(resolved["window_utc"]))  # type: ignore[arg-type]
    merged = engine.merge_windows(windows)
    status = "pending_verification" if any_pending or not merged else "confirmed"
    return merged, issues, status


def _busy_snapshot_for(
    db: Session, grant: BusyGrant | None, owner: User | None
) -> dict[str, Any]:
    if grant is None or owner is None:
        return {
            "grant_status": "none",
            "revision": None,
            "hash": None,
            "intervals": [],
            "coverage": None,
        }
    state = db.get(BusyState, owner.id)
    blocks = db.scalars(
        select(BusyBlock).where(BusyBlock.owner_id == owner.id).order_by(
            BusyBlock.start_utc_min, BusyBlock.id
        )
    ).all()
    intervals = [busy_block_dict(b) for b in blocks]
    coverage = None
    if state is not None and state.coverage_start_utc_min is not None and state.coverage_end_utc_min is not None:
        coverage = (state.coverage_start_utc_min, state.coverage_end_utc_min)
    return {
        "grant_status": grant.status,
        "revision": state.revision if state else 0,
        "hash": engine.snapshot_hash(intervals),
        "intervals": intervals,
        "coverage": coverage,
    }


def create_request(db: Session, user: User, body: SchedRequestCreate) -> dict[str, Any]:
    if body.search_end_utc_min <= body.search_start_utc_min:
        raise ApiError(
            422,
            "SEARCH_WINDOW_INVALID",
            "有限 UTC 搜索窗必须满足 search_end_utc_min > search_start_utc_min",
        )
    table = tz.load_table()
    # 罚分表先整体校验（重叠/越界直接 422）。
    for pi, pin in enumerate(body.participants):
        try:
            engine.parse_penalty_table([t.model_dump() for t in pin.penalty_table])
        except engine.SchedulingError as exc:
            raise ApiError(422, "PENALTY_TABLE_INVALID", f"参与者 {pin.label}：{exc}") from exc
        _load_table_and_zone(table, pin.source_zone_id)
        for spec in pin.work_intervals:
            try:
                engine.normalize_work_interval(spec.model_dump())
            except engine.SchedulingError as exc:
                raise ApiError(422, "INVALID_WORK_INTERVAL", f"参与者 {pin.label}：{exc}") from exc

    req = SchedRequest(
        organizer_id=user.id,
        title=body.title.strip(),
        search_start_utc_min=body.search_start_utc_min,
        search_end_utc_min=body.search_end_utc_min,
        duration_min=body.duration_min,
        grid_min=body.grid_min,
        top_n=body.top_n,
        require_full_coverage=body.require_full_coverage,
    )
    db.add(req)
    db.flush()
    for pin in body.participants:
        p = SchedParticipant(
            request_id=req.id,
            user_id=pin.user_id,
            grant_id=pin.grant_id,
            client_key=pin.client_key or f"p{len(req.participants) + 1}",
            label=pin.label.strip(),
            source_zone_id=pin.source_zone_id,
            work_spec_json=json.dumps([w.model_dump() for w in pin.work_intervals], ensure_ascii=False),
            penalty_table_json=json.dumps([t.model_dump() for t in pin.penalty_table], ensure_ascii=False),
        )
        # 校验授权归属并解析工作窗，落库初始状态。
        _resolve_participant_grant(db, user, p)
        windows, issues, status = _resolve_work_for_participant(table, p)
        p.work_status = status
        p.work_windows_json = json.dumps(windows)
        p.work_issues_json = json.dumps(issues, ensure_ascii=False)
        db.add(p)
    db.commit()
    db.refresh(req)
    return request_dict(db, req)


def list_requests(db: Session, user: User) -> list[dict[str, Any]]:
    reqs = db.scalars(
        select(SchedRequest)
        .where(SchedRequest.organizer_id == user.id)
        .order_by(SchedRequest.id.desc())
    ).all()
    return [request_dict(db, r) for r in reqs]


def delete_request(db: Session, user: User, request_id: int) -> None:
    req = get_owned_request(db, user, request_id)
    db.delete(req)  # DB 级 ON DELETE CASCADE：参与者/建议缓存/草稿一并清理
    db.commit()


def build_suggestion(db: Session, user: User, req: SchedRequest, body: SchedSuggestBody | None) -> dict[str, Any]:
    table = tz.load_table()
    person_inputs: list[engine.PersonInput] = []
    snapshots: list[dict[str, Any]] = []
    work_summary: list[dict[str, Any]] = []

    for p in sorted(req.participants, key=lambda x: x.id):
        grant, owner = _resolve_participant_grant(db, user, p)
        snap = _busy_snapshot_for(db, grant, owner)
        if snap["grant_status"] == "revoked":
            raise ApiError(
                403,
                "GRANT_REVOKED",
                f"参与者 {p.label} 的忙闲授权已撤回，建议已取消且缓存已清除；请重新取得授权或移除该参与者",
                extra={"participant_id": p.id, "label": p.label, "grant_id": p.grant_id},
            )
        windows, issues, status = _resolve_work_for_participant(table, p)
        # 回写最新解析结果（策略/资料若有变更可在重新计算时生效）。
        p.work_status = status
        p.work_windows_json = json.dumps(windows)
        p.work_issues_json = json.dumps(issues, ensure_ascii=False)

        person_dict = {
            "key": f"p{p.id}",
            "participant_id": p.id,
            "label": p.label,
            "source_zone_id": p.source_zone_id,
            "windows_utc": windows,
            "penalty_table": json.loads(p.penalty_table_json),
            "busy_intervals": snap["intervals"],
            "coverage_start_utc_min": snap["coverage"][0] if snap["coverage"] else None,
            "coverage_end_utc_min": snap["coverage"][1] if snap["coverage"] else None,
        }
        person_inputs.append(engine.PersonInput.from_dict(table, person_dict))

        snapshots.append(
            {
                "participant_id": p.id,
                "client_key": p.client_key,
                "label": p.label,
                "user_id": p.user_id,
                "grant_id": p.grant_id,
                "grant_status": snap["grant_status"],
                "owner_id": owner.id if owner else None,
                "revision": snap["revision"],
                "snapshot_hash": snap["hash"],
                "coverage_start_utc_min": snap["coverage"][0] if snap["coverage"] else None,
                "coverage_end_utc_min": snap["coverage"][1] if snap["coverage"] else None,
                "busy_interval_count": len(snap["intervals"]),
            }
        )
        work_summary.append(
            {
                "participant_id": p.id,
                "label": p.label,
                "source_zone_id": p.source_zone_id,
                "work_status": status,
                "windows_utc": [list(w) for w in windows],
                "issues": issues,
            }
        )

    top_n = body.top_n if body is not None and body.top_n is not None else req.top_n
    require_cov = (
        body.require_full_coverage
        if body is not None and body.require_full_coverage is not None
        else req.require_full_coverage
    )
    result = engine.enumerate_candidates(
        search_start_utc=req.search_start_utc_min,
        search_end_utc=req.search_end_utc_min,
        duration_min=req.duration_min,
        grid_min=req.grid_min,
        persons=person_inputs,
        top_n=top_n,
        require_full_coverage=require_cov,
    )
    result["request"] = {
        "id": req.id,
        "title": req.title,
        "search_start_utc_min": req.search_start_utc_min,
        "search_end_utc_min": req.search_end_utc_min,
        "duration_min": req.duration_min,
        "grid_min": req.grid_min,
        "top_n": top_n,
        "require_full_coverage": require_cov,
    }
    result["snapshots"] = snapshots
    result["work"] = work_summary
    result["generated_at"] = _utcnow().isoformat()
    return result


def run_suggestion(db: Session, user: User, request_id: int, body: SchedSuggestBody | None) -> dict[str, Any]:
    req = get_owned_request(db, user, request_id)
    result = build_suggestion(db, user, req, body)
    sug = SchedSuggestion(
        request_id=req.id,
        request_hash=engine.snapshot_hash(
            [{"segment_key": f"req-{req.id}-{req.updated_at}", "start_utc_min": 0, "end_utc_min": 1}]
        ),
        result_json=json.dumps(result, ensure_ascii=False, default=str),
    )
    db.add(sug)
    db.commit()
    db.refresh(sug)
    result["suggestion_id"] = sug.id
    # 把 suggestion_id 补进缓存结果，便于 GET 回放一致
    sug.result_json = json.dumps(result, ensure_ascii=False, default=str)
    db.commit()
    return result


def get_suggestion(db: Session, user: User, suggestion_id: int) -> dict[str, Any]:
    sug = db.get(SchedSuggestion, suggestion_id)
    if sug is None:
        raise ApiError(404, "SUGGESTION_NOT_FOUND", f"建议缓存 {suggestion_id} 不存在（可能因授权撤回被清除）")
    req = db.get(SchedRequest, sug.request_id)
    if req is None or req.organizer_id != user.id:
        raise ApiError(404, "SUGGESTION_NOT_FOUND", f"建议缓存 {suggestion_id} 不存在")
    return {
        "suggestion_id": sug.id,
        "request_id": sug.request_id,
        "created_at": sug.created_at.isoformat() if sug.created_at else None,
        "result": json.loads(sug.result_json),
    }


# ---------------------------------------------------------------------------
# 邀请草稿 + 提交前复核 + 正式创建
# ---------------------------------------------------------------------------

def create_draft(db: Session, user: User, body: DraftCreate) -> dict[str, Any]:
    sug = db.get(SchedSuggestion, body.suggestion_id)
    if sug is None:
        raise ApiError(404, "SUGGESTION_NOT_FOUND", "建议不存在或已随授权撤回被清除，请重新生成建议")
    req = db.get(SchedRequest, sug.request_id)
    if req is None or req.organizer_id != user.id:
        raise ApiError(404, "SUGGESTION_NOT_FOUND", "建议不存在或不属于当前账号")
    result = json.loads(sug.result_json)
    cand = next((c for c in result.get("candidates", []) if c["start_utc_min"] == body.start_utc_min), None)
    if cand is None:
        raise ApiError(
            400,
            "CANDIDATE_NOT_IN_SUGGESTION",
            "所选 UTC 起点不在该建议返回的候选中；请基于最新建议重新选择",
        )
    table = tz.load_table()
    _load_table_and_zone(table, body.organizer_zone_id)

    if body.calendar_id is not None:
        cal = get_owned_calendar(db, user, body.calendar_id)
        calendar_id = cal.id
    else:
        cal = db.scalar(select(Calendar).where(Calendar.owner_id == user.id).order_by(Calendar.id))
        if cal is None:
            raise ApiError(400, "NO_CALENDAR", "当前账号没有可用日历，请先创建日历")
        calendar_id = cal.id

    draft = SchedDraft(
        request_id=req.id,
        suggestion_id=sug.id,
        organizer_id=user.id,
        calendar_id=calendar_id,
        title=body.title.strip(),
        description=body.description or "",
        organizer_zone_id=body.organizer_zone_id,
        start_utc_min=cand["start_utc_min"],
        end_utc_min=cand["end_utc_min"],
        status="draft",
        baseline_json=json.dumps(result.get("snapshots", []), ensure_ascii=False),
    )
    db.add(draft)
    db.commit()
    db.refresh(draft)
    return draft_dict(draft)


def list_drafts(db: Session, user: User) -> list[dict[str, Any]]:
    rows = db.scalars(
        select(SchedDraft).where(SchedDraft.organizer_id == user.id).order_by(SchedDraft.id.desc())
    ).all()
    return [draft_dict(d) for d in rows]


def _revalidate_core(db: Session, user: User, draft: SchedDraft) -> dict[str, Any]:
    """按最新工作窗与冻结忙闲快照复核草稿槽位；返回完整报告并落脱敏检查摘要。"""
    req = db.get(SchedRequest, draft.request_id) if draft.request_id is not None else None
    baseline = {b.get("participant_id"): b for b in json.loads(draft.baseline_json or "[]")}
    person_checks: list[dict[str, Any]] = []
    if req is not None:
        table = tz.load_table()
        for p in sorted(req.participants, key=lambda x: x.id):
            grant, owner = _resolve_participant_grant(db, user, p)
            snap = _busy_snapshot_for(db, grant, owner)
            windows, _issues, _status = _resolve_work_for_participant(table, p)
            b = baseline.get(p.id, {})
            person_checks.append(
                {
                    "key": f"p{p.id}",
                    "label": p.label,
                    "source_zone_id": p.source_zone_id,
                    "grant_status": snap["grant_status"],
                    "baseline_revision": b.get("revision"),
                    "current_revision": snap["revision"],
                    "snapshot_hash_baseline": b.get("snapshot_hash"),
                    "snapshot_hash_current": snap["hash"],
                    "windows_utc": [list(w) for w in windows],
                    "busy_intervals": snap["intervals"],
                    "coverage": list(snap["coverage"]) if snap["coverage"] else None,
                }
            )
    report = engine.check_slot(
        start_utc=draft.start_utc_min,
        end_utc=draft.end_utc_min,
        person_checks=person_checks,
    )
    # 持久化脱敏摘要：只留失效区段键，不留忙段坐标内容。
    sanitized = {
        "ok": report["ok"],
        "revision_changed_any": report["revision_changed_any"],
        "checked_at": _utcnow().isoformat(),
        "checks": [
            {
                "key": c["key"],
                "label": c["label"],
                "state": c["state"],
                "grant_status": c["grant_status"],
                "revision_changed": c["revision_changed"],
                "baseline_revision": c["baseline_revision"],
                "current_revision": c["current_revision"],
                "work_ok": c["work_ok"],
                "coverage_ok": c["coverage_ok"],
                "overlapping_segment_keys": [s["segment_key"] for s in c["overlapping_segments"]],
                "message": c.get("message"),
            }
            for c in report["checks"]
        ],
    }
    draft.last_check_json = json.dumps(sanitized, ensure_ascii=False)
    draft.status = "invalidated" if not report["ok"] else ("created" if draft.event_uid else "draft")
    db.commit()
    return report


def revalidate_draft(db: Session, user: User, draft_id: int) -> dict[str, Any]:
    draft = get_owned_draft(db, user, draft_id)
    report = _revalidate_core(db, user, draft)
    db.refresh(draft)
    return {"draft": draft_dict(draft), "revalidation": report}


def create_event_from_draft(
    db: Session, user: User, draft_id: int, body: DraftCreateEvent | None
) -> dict[str, Any]:
    draft = get_owned_draft(db, user, draft_id)
    report = _revalidate_core(db, user, draft)
    if not report["ok"]:
        db.refresh(draft)
        raise ApiError(
            409,
            "DRAFT_REVALIDATION_FAILED",
            "正式创建前重新核忙闲未通过：存在修订变化导致的失效区段或授权撤回；"
            "未凭旧建议写入任何日历，请调整候选后重试",
            extra={"revalidation": report, "draft": draft_dict(draft)},
        )
    if draft.event_uid:
        existing = db.scalar(select(Event).where(Event.uid == draft.event_uid))
        if existing is not None:
            return {"draft": draft_dict(draft), "event": event_dict(existing), "revalidation": report,
                    "idempotent": True}

    calendar_id = draft.calendar_id
    if body is not None and body.calendar_id is not None:
        cal = get_owned_calendar(db, user, body.calendar_id)
        calendar_id = cal.id
    elif calendar_id is not None:
        get_owned_calendar(db, user, calendar_id)
    else:
        cal = db.scalar(select(Calendar).where(Calendar.owner_id == user.id).order_by(Calendar.id))
        if cal is None:
            raise ApiError(400, "NO_CALENDAR", "当前账号没有可用日历")
        calendar_id = cal.id

    table = tz.load_table()
    _load_table_and_zone(table, draft.organizer_zone_id)

    ev = Event(
        uid=new_uid(),
        calendar_id=calendar_id,
        title=draft.title.strip(),
        description=draft.description or "",
        created_zone_id=draft.organizer_zone_id,
        start_utc_min=draft.start_utc_min,
        end_utc_min=draft.end_utc_min,
        duration_min=draft.end_utc_min - draft.start_utc_min,
        revision=1,
    )
    db.add(ev)
    db.flush()  # 确保 uid 等客户端默认值已落定，再回写草稿关联
    draft.calendar_id = calendar_id
    draft.status = "created"
    draft.event_uid = ev.uid
    db.commit()
    db.refresh(ev)
    db.refresh(draft)
    # 只写组织者自己的日历；绝不向参与者日历写入（不抢写他人日历）。
    return {"draft": draft_dict(draft), "event": event_dict(ev), "revalidation": report}


def delete_draft(db: Session, user: User, draft_id: int) -> None:
    draft = get_owned_draft(db, user, draft_id)
    db.delete(draft)
    db.commit()
