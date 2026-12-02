"""请求/响应 Schema。本地时间输入只含日期与当日分钟（无浏览器时区）。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class LocalTimeInput(BaseModel):
    """作者在某个虚构时区里看到的本地墙钟时间。

    choice 仅在反解出两个实际时刻时使用："earlier"=早一次（UTC 较小），
    "later"=晚一次；也可直接传候选 utc_min 整数。零解时服务端拒绝。
    """

    date: str = Field(description="本地日期 YYYY-MM-DD（虚构偏移表轴）")
    minute_of_day: int = Field(ge=0, lt=1440, description="当日分钟 0..1439")
    choice: Literal["earlier", "later"] | int | None = None


class RegisterRequest(BaseModel):
    username: str = Field(min_length=2, max_length=64, pattern=r"^[A-Za-z0-9_.\-]+$")
    display_name: str = Field(min_length=1, max_length=128)
    password: str = Field(min_length=6, max_length=200)


class LoginRequest(BaseModel):
    username: str
    password: str


class CalendarCreate(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    color: str = Field(default="#4f6ef7", max_length=16)


class CalendarUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=128)
    color: str | None = Field(default=None, max_length=16)
    is_visible: bool | None = None


class EventCreate(BaseModel):
    calendar_id: int
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10000)
    created_zone_id: str
    start: LocalTimeInput
    end: LocalTimeInput
    operation_id: str | None = None


class EventUpdate(BaseModel):
    title: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=10000)
    calendar_id: int | None = None
    created_zone_id: str | None = None
    start: LocalTimeInput | None = None
    end: LocalTimeInput | None = None
    # 拖拽调整结束手柄时可直接给 UTC 整数分钟（服务端据此核正时长）；
    # 表单编辑走 start/end 本地反解。二者同时存在时本地字段优先。
    start_utc_min: int | None = None
    end_utc_min: int | None = None
    expected_revision: int | None = None
    operation_id: str | None = None


class EventMove(BaseModel):
    """拖拽移动：给出落点的 UTC 起始分钟；默认保留事件原 UTC 持续分钟。"""

    start_utc_min: int
    duration_min: int | None = None
    expected_revision: int | None = None
    operation_id: str | None = None


class ResolveLocalRequest(BaseModel):
    zone_id: str
    date: str
    minute_of_day: int = Field(ge=0, lt=1440)


class OperationQueryResponse(BaseModel):
    operation_id: str
    kind: str
    status_code: int
    response: dict | list | None = None


# ---------------------------------------------------------------------------
# 共同空闲建议（feature-2）
# ---------------------------------------------------------------------------

class PenaltyTierIn(BaseModel):
    """单人罚分区间：按其源时区本地开始的当日分钟命中，半开 [start_min,end_min)。"""

    start_min: int = Field(ge=0, le=1439)
    end_min: int = Field(ge=1, le=1440)
    penalty: int = Field(default=0, ge=0, le=100000)


class WorkIntervalIn(BaseModel):
    """源时区本地工作区间；只给 start 日期/分钟且 end_min<=start_min 时按跨午夜处理。"""

    start_date: str = Field(min_length=8, max_length=10)
    start_min: int = Field(ge=0, lt=1440)
    end_date: str | None = Field(default=None, min_length=8, max_length=10)
    end_min: int = Field(ge=0, lt=1440)
    # 端点反解出现两解时，本人明确的早/晚策略（或显式 utc_min）；零解仍待核。
    start_choice: Literal["earlier", "later"] | int | None = None
    end_choice: Literal["earlier", "later"] | int | None = None


class ParticipantIn(BaseModel):
    client_key: str | None = Field(default=None, max_length=64)
    user_id: int | None = None
    grant_id: int | None = None
    label: str = Field(min_length=1, max_length=128)
    source_zone_id: str = Field(min_length=1, max_length=64)
    work_intervals: list[WorkIntervalIn] = Field(min_length=1, max_length=20)
    penalty_table: list[PenaltyTierIn] = Field(default_factory=list, max_length=40)


class SchedRequestCreate(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    search_start_utc_min: int
    search_end_utc_min: int
    duration_min: int = Field(gt=0, le=100000)
    grid_min: int = Field(gt=0, le=1440)
    top_n: int = Field(default=10, ge=1, le=100)
    require_full_coverage: bool = False
    participants: list[ParticipantIn] = Field(min_length=1, max_length=12)


class SchedSuggestBody(BaseModel):
    top_n: int | None = Field(default=None, ge=1, le=100)
    require_full_coverage: bool | None = None


class GrantCreate(BaseModel):
    """授权由授权人（当前登录同事）发起，指定被授权组织者的用户名或 id。"""

    grantee_username: str | None = Field(default=None, max_length=64)
    grantee_id: int | None = None


class BusyBlockCreate(BaseModel):
    start_utc_min: int
    end_utc_min: int
    segment_key: str | None = Field(default=None, max_length=80)


class BusyCoverageUpdate(BaseModel):
    coverage_start_utc_min: int | None = None
    coverage_end_utc_min: int | None = None


class DraftCreate(BaseModel):
    suggestion_id: int
    start_utc_min: int
    title: str = Field(min_length=1, max_length=200)
    description: str = Field(default="", max_length=10000)
    calendar_id: int | None = None
    organizer_zone_id: str = Field(default="FIC-ALPHA", max_length=64)


class DraftCreateEvent(BaseModel):
    calendar_id: int | None = None
