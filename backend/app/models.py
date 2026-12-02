"""ORM 模型：本地虚构账号、会话、日历、事件、幂等操作记录。"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uid() -> str:
    return uuid.uuid4().hex


class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(64), unique=True, index=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False)
    password_hash: Mapped[str] = mapped_column(String(256), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    calendars: Mapped[list["Calendar"]] = relationship(
        back_populates="owner", cascade="all, delete-orphan"
    )


class SessionToken(Base):
    __tablename__ = "sessions"

    token: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class Calendar(Base):
    __tablename__ = "calendars"
    __table_args__ = (UniqueConstraint("owner_id", "name", name="uq_calendar_owner_name"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False)
    color: Mapped[str] = mapped_column(String(16), default="#4f6ef7", nullable=False)
    is_visible: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    owner: Mapped[User] = relationship(back_populates="calendars")
    events: Mapped[list["Event"]] = relationship(
        back_populates="calendar", cascade="all, delete-orphan"
    )


class Event(Base):
    """单次会议。时间以 UTC 整数分钟存储；区间左闭右开且 end > start。"""

    __tablename__ = "events"
    __table_args__ = (
        CheckConstraint("end_utc_min > start_utc_min", name="ck_event_end_after_start"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    uid: Mapped[str] = mapped_column(String(32), unique=True, index=True, nullable=False, default=new_uid)
    calendar_id: Mapped[int] = mapped_column(
        ForeignKey("calendars.id", ondelete="CASCADE"), index=True, nullable=False
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    # 创建时作者使用的虚构时区（仅用于详情回显与创作语境；投影随显示区改变）
    created_zone_id: Mapped[str] = mapped_column(String(64), nullable=False)
    start_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    duration_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # 种子数据的确定性键（普通用户事件为空），保证 seed 幂等
    seed_key: Mapped[str | None] = mapped_column(String(80), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    calendar: Mapped[Calendar] = relationship(back_populates="events")


class OperationRecord(Base):
    """幂等操作记录：同一 operation_id 的重试返回首次结果；响应未知时可按号查询。"""

    __tablename__ = "operations"

    operation_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    status_code: Mapped[int] = mapped_column(Integer, nullable=False)
    response_json: Mapped[str] = mapped_column(Text, nullable=False)  # JSON 字符串
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


# ---------------------------------------------------------------------------
# 共同空闲建议（feature-2）
# ---------------------------------------------------------------------------

class BusyGrant(Base):
    """忙闲授权：授权人（grantor，同事）允许被授权人（grantee，组织者）读取其忙闲。

    撤回（status=revoked）后，组织者侧的建议缓存由服务层级联删除，
    忙闲接口立即拒绝；已生成的邀请草稿只保留组织者自填信息。
    """

    __tablename__ = "busy_grants"
    __table_args__ = (
        UniqueConstraint("grantor_id", "grantee_id", "seed_key", name="uq_busy_grant_seed"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    grantor_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    grantee_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    status: Mapped[str] = mapped_column(String(16), default="active", nullable=False)  # active|revoked
    seed_key: Mapped[str | None] = mapped_column(String(80), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class BusyState(Base):
    """每个忙闲所有者的冻结修订号与忙闲覆盖范围（覆盖之外未知）。"""

    __tablename__ = "busy_states"

    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    revision: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    coverage_start_utc_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    coverage_end_utc_min: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )


class BusyBlock(Base):
    """授权忙闲接口背后的忙区间：**只有时间与稳定区段键，刻意不存标题/描述**。

    接口只返回冻结修订下的这些区间与覆盖范围；任何响应都不会带出事件标题。
    """

    __tablename__ = "busy_blocks"
    __table_args__ = (
        CheckConstraint("end_utc_min > start_utc_min", name="ck_busy_block_end_after_start"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    owner_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    segment_key: Mapped[str] = mapped_column(String(80), unique=True, index=True, nullable=False)
    start_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    seed_key: Mapped[str | None] = mapped_column(String(80), unique=True, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class SchedRequest(Base):
    """一次共同空闲征询：组织者给定的有限 UTC 搜索窗、时长、网格与排序参数。"""

    __tablename__ = "sched_requests"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    organizer_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    seed_key: Mapped[str | None] = mapped_column(String(80), unique=True, nullable=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    search_start_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    search_end_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    duration_min: Mapped[int] = mapped_column(Integer, nullable=False)
    grid_min: Mapped[int] = mapped_column(Integer, nullable=False)
    top_n: Mapped[int] = mapped_column(Integer, default=10, nullable=False)
    require_full_coverage: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )

    participants: Mapped[list["SchedParticipant"]] = relationship(
        back_populates="request", cascade="all, delete-orphan"
    )


class SchedParticipant(Base):
    """征询中的一位同事：源时区、本地工作区间原文、罚分表与解析后的确认窗。

    工作窗解析状态在创建/读取时由引擎确定性重算；``work_windows_json`` 存
    最近一次解析出的已确认 UTC 窗（待核时为空），``work_issues_json`` 存
    零解/两解问题与候选。
    """

    __tablename__ = "sched_participants"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    request_id: Mapped[int] = mapped_column(
        ForeignKey("sched_requests.id", ondelete="CASCADE"), index=True, nullable=False
    )
    user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=True
    )
    grant_id: Mapped[int | None] = mapped_column(
        ForeignKey("busy_grants.id", ondelete="CASCADE"), nullable=True
    )
    client_key: Mapped[str] = mapped_column(String(64), default="", nullable=False)
    label: Mapped[str] = mapped_column(String(128), nullable=False)
    source_zone_id: Mapped[str] = mapped_column(String(64), nullable=False)
    work_spec_json: Mapped[str] = mapped_column(Text, nullable=False)
    penalty_table_json: Mapped[str] = mapped_column(Text, nullable=False)
    work_status: Mapped[str] = mapped_column(String(24), default="pending_verification", nullable=False)
    work_windows_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    work_issues_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)

    request: Mapped[SchedRequest] = relationship(back_populates="participants")


class SchedSuggestion(Base):
    """一次建议计算的冻结结果缓存（含当时各参与者忙闲修订/快照）。

    授权撤回时按请求级联删除本行——「取消建议及缓存」；``GET`` 可按 id 查询。
    """

    __tablename__ = "sched_suggestions"

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    request_id: Mapped[int] = mapped_column(
        ForeignKey("sched_requests.id", ondelete="CASCADE"), index=True, nullable=False
    )
    request_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    result_json: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)


class SchedDraft(Base):
    """选中候选后生成的**邀请草稿**：只存组织者自填信息与所选 UTC 槽位。

    刻意不存任何他人忙区间内容；仅存基线修订/哈希用于提交前漂移核对。
    正式创建事件前必须重新核忙闲；核对失败返回失效区段且不写日历。
    """

    __tablename__ = "sched_drafts"
    __table_args__ = (
        CheckConstraint("end_utc_min > start_utc_min", name="ck_sched_draft_end_after_start"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    request_id: Mapped[int | None] = mapped_column(
        ForeignKey("sched_requests.id", ondelete="CASCADE"), index=True, nullable=True
    )
    suggestion_id: Mapped[int | None] = mapped_column(
        ForeignKey("sched_suggestions.id", ondelete="SET NULL"), nullable=True
    )
    organizer_id: Mapped[int] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, nullable=False
    )
    calendar_id: Mapped[int | None] = mapped_column(
        ForeignKey("calendars.id", ondelete="CASCADE"), nullable=True
    )
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    description: Mapped[str] = mapped_column(Text, default="", nullable=False)
    organizer_zone_id: Mapped[str] = mapped_column(String(64), default="FIC-ALPHA", nullable=False)
    start_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    end_utc_min: Mapped[int] = mapped_column(BigInteger, nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="draft", nullable=False)  # draft|invalidated|created
    baseline_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    last_check_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    event_uid: Mapped[str | None] = mapped_column(String(32), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_utcnow, onupdate=_utcnow, nullable=False
    )
