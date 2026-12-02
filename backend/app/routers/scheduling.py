"""共同空闲建议 API：排程征询、网格候选、授权忙闲、草稿复核与正式创建。

所有端点除登录外均需 Bearer 令牌；组织者只能访问自己的征询/草稿，
忙闲接口要求所有者本人或有效授权。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from .. import scheduling_service as ssvc
from ..database import get_db
from ..deps import get_current_user
from ..models import User
from ..schemas import (
    BusyBlockCreate,
    BusyCoverageUpdate,
    DraftCreate,
    DraftCreateEvent,
    GrantCreate,
    SchedRequestCreate,
    SchedSuggestBody,
)

router = APIRouter(prefix="/api/scheduling", tags=["scheduling"])


# ---- 排程征询（配置 + 建议缓存） -----------------------------------------

@router.get("/requests")
def list_requests(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"requests": ssvc.list_requests(db, user)}


@router.post("/requests", status_code=201)
def create_request(
    body: SchedRequestCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return {"request": ssvc.create_request(db, user, body)}


@router.get("/requests/{request_id}")
def get_request(
    request_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return {"request": ssvc.request_dict(db, ssvc.get_owned_request(db, user, request_id))}


@router.delete("/requests/{request_id}", status_code=200)
def delete_request(
    request_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    ssvc.delete_request(db, user, request_id)
    return {"ok": True, "deleted_request_id": request_id}


@router.post("/requests/{request_id}/suggest")
def suggest(
    request_id: int,
    body: SchedSuggestBody | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    # 允许空 body（使用请求保存的 top_n / 覆盖策略）。
    return ssvc.run_suggestion(db, user, request_id, body or SchedSuggestBody())


@router.get("/suggestions/{suggestion_id}")
def get_suggestion(
    suggestion_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ssvc.get_suggestion(db, user, suggestion_id)


# ---- 忙闲授权 -------------------------------------------------------------

@router.get("/grants")
def list_grants(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"grants": ssvc.list_grants(db, user)}


@router.post("/grants", status_code=201)
def create_grant(
    body: GrantCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    g = ssvc.create_grant(db, user, body)
    return {"grant": ssvc.grant_dict(g, db.get(User, g.grantor_id), db.get(User, g.grantee_id))}


@router.post("/grants/{grant_id}/revoke")
def revoke_grant(
    grant_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ssvc.revoke_grant(db, user, grant_id)


# ---- 已授权忙闲接口（无标题；冻结修订 + 覆盖范围） ------------------------

@router.get("/busy-free/{owner_id}")
def busy_free(
    owner_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ssvc.busy_free_feed(db, user, owner_id)


# ---- 忙闲数据写入/管理（忙段所有者本人；供演示场景与对接日历源） ----------

@router.get("/busy-blocks")
def list_busy_blocks(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return ssvc.list_busy_blocks(db, user)


@router.post("/busy-blocks", status_code=201)
def add_busy_block(
    body: BusyBlockCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ssvc.add_busy_block(db, user, body)


@router.delete("/busy-blocks/{segment_key}", status_code=200)
def delete_busy_block(
    segment_key: str,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ssvc.delete_busy_block(db, user, segment_key)


@router.put("/busy-coverage")
def update_busy_coverage(
    body: BusyCoverageUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ssvc.update_busy_coverage(db, user, body)


# ---- 邀请草稿：选择候选 -> 草稿 -> 复核 -> 正式创建 -----------------------

@router.get("/drafts")
def list_drafts(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return {"drafts": ssvc.list_drafts(db, user)}


@router.post("/drafts", status_code=201)
def create_draft(
    body: DraftCreate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return {"draft": ssvc.create_draft(db, user, body)}


@router.get("/drafts/{draft_id}")
def get_draft(
    draft_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return {"draft": ssvc.draft_dict(ssvc.get_owned_draft(db, user, draft_id))}


@router.post("/drafts/{draft_id}/revalidate")
def revalidate_draft(
    draft_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ssvc.revalidate_draft(db, user, draft_id)


@router.post("/drafts/{draft_id}/create-event", status_code=201)
def create_event_from_draft(
    draft_id: int,
    body: DraftCreateEvent | None = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    return ssvc.create_event_from_draft(db, user, draft_id, body or DraftCreateEvent())


@router.delete("/drafts/{draft_id}", status_code=200)
def delete_draft(
    draft_id: int,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    ssvc.delete_draft(db, user, draft_id)
    return {"ok": True, "deleted_draft_id": draft_id}
