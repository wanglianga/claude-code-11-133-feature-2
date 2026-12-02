"""幂等演示种子数据。

固定场景日 2026-01-01（FIC-ALPHA 锚点偏移表生效日）：
* 贯穿长会 L：本地 01:00 -> 次日 00:00（UTC [0,1380)，横跨两次偏移跳变）；
* 早间密会组：A1/A2 同在本地 06:10-06:40 重复窗口，分别显式选「早一次」
  (UTC [250,280), +120) 与「晚一次」(UTC [310,340), +60)，另加 B0/M3/M4/M5
  形成连通密会链；
* 晚间密会组 E1..E4（19:00-21:30，半开边界 end==start 不复叠）；
* 跨午夜会 X1：01-01 23:30 -> 01-02 00:30，产生两个本地日切片；
* 跨区会 ZB1：FIC-BETA 创作 10:00-11:00（UTC [180,240)），在 ALPHA 投影为 05:00-06:00。
另在运行当天日期补少量今日会议，使默认日视图非空。

用法：
    python -m app.seed            # 幂等初始化
    python -m app.seed --reset   # 删除三个演示账号及其数据后重建
"""

from __future__ import annotations

import argparse
import json
from datetime import date, timedelta

from sqlalchemy import select

from . import scheduling as sched_engine
from . import tzengine as tz
from .database import SessionLocal, init_db
from .models import (
    BusyBlock,
    BusyGrant,
    BusyState,
    Calendar,
    Event,
    SchedParticipant,
    SchedRequest,
    User,
)
from .security import hash_password

DEMO_PASSWORD = "fictional123"
SPECIAL_DATE = "2026-01-01"


def _get_or_create_user(db, username: str, display_name: str) -> User:
    user = db.scalar(select(User).where(User.username == username))
    if user is None:
        user = User(username=username, display_name=display_name, password_hash=hash_password(DEMO_PASSWORD))
        db.add(user)
        db.commit()
        db.refresh(user)
    return user


def _get_or_create_calendar(db, owner: User, name: str, color: str) -> Calendar:
    cal = db.scalar(select(Calendar).where(Calendar.owner_id == owner.id, Calendar.name == name))
    if cal is None:
        cal = Calendar(owner_id=owner.id, name=name, color=color)
        db.add(cal)
        db.commit()
        db.refresh(cal)
    return cal


def _add_event(
    db,
    calendar: Calendar,
    seed_key: str,
    title: str,
    description: str,
    zone_id: str,
    start_date: str,
    start_min: int,
    end_date: str,
    end_min: int,
    *,
    start_choice: str | int | None = None,
    end_choice: str | int | None = None,
) -> Event:
    existing = db.scalar(select(Event).where(Event.seed_key == seed_key))
    if existing is not None:
        return existing
    table = tz.load_table()
    zone = tz.get_zone(table, zone_id)
    sc = tz.resolve_or_raise(zone, start_date, start_min, start_choice)
    ec = tz.resolve_or_raise(zone, end_date, end_min, end_choice)
    if ec.utc_min <= sc.utc_min:
        raise RuntimeError(f"种子事件 {seed_key} 终点不晚于起点: {sc.utc_min} -> {ec.utc_min}")
    ev = Event(
        calendar_id=calendar.id,
        title=title,
        description=description,
        created_zone_id=zone_id,
        start_utc_min=sc.utc_min,
        end_utc_min=ec.utc_min,
        duration_min=ec.utc_min - sc.utc_min,
        revision=1,
        seed_key=seed_key,
    )
    db.add(ev)
    db.commit()
    db.refresh(ev)
    return ev


def seed_all(reset: bool = False) -> dict[str, int]:
    init_db()
    db = SessionLocal()
    try:
        if reset:
            for username in ("ana", "bo", "chen"):
                u = db.scalar(select(User).where(User.username == username))
                if u is not None:
                    db.delete(u)
                    db.commit()

        ana = _get_or_create_user(db, "ana", "Ana（跨区组织者）")
        bo = _get_or_create_user(db, "bo", "Bo（成员）")
        chen = _get_or_create_user(db, "chen", "Chen（成员）")

        main_cal = _get_or_create_calendar(db, ana, "跨区项目主日历", "#4f6ef7")
        collab_cal = _get_or_create_calendar(db, ana, "跨区协作日历", "#db2777")
        bo_cal = _get_or_create_calendar(db, bo, "Bo 的日历", "#16a34a")
        chen_cal = _get_or_create_calendar(db, chen, "Chen 的日历", "#d97706")

        d = SPECIAL_DATE
        d2 = "2026-01-02"

        # ---- 贯穿长会（桥接早晚两组，横跨两次偏移跳变）----
        _add_event(
            db, main_cal, "seed-long-all-day",
            "【贯穿长会】跨地区全天对齐会（横跨跳变/回拨）",
            "UTC [0,1380)，本地 Alpha 01:00 至次日 00:00（终点 1380 恰为 01-02 日界，"
            "左闭右开故在 01-01 为一个聚合日切片，内含 3 个偏移几何段 [01:00-03:00]/[04:00-07:00]/[06:00-24:00]）。",
            "FIC-ALPHA", d, 60, d2, 0,
        )

        # ---- 早间密会组 ----
        _add_event(
            db, main_cal, "seed-morning-a1-earlier",
            "早间密会 A1｜重复时刻选「早一次」06:10-06:40",
            "本地 06:10-06:40 位于回拨重复窗口；显式选择早一次，实际 UTC [250,280)，偏移 +120。",
            "FIC-ALPHA", d, 6 * 60 + 10, d, 6 * 60 + 40,
            start_choice="earlier", end_choice="earlier",
        )
        _add_event(
            db, main_cal, "seed-morning-a2-later",
            "早间密会 A2｜重复时刻选「晚一次」06:10-06:40",
            "同一钟面 06:10-06:40 的另一个实际时刻；显式选择晚一次，实际 UTC [310,340)，偏移 +60。",
            "FIC-ALPHA", d, 6 * 60 + 10, d, 6 * 60 + 40,
            start_choice="later", end_choice="later",
        )
        _add_event(
            db, main_cal, "seed-morning-b0-bridge",
            "早间密会 B0｜06:35-07:25 衔接枢纽",
            "把重复时刻 pair 与 07:15 后的密会链连成同一冲突连通组。",
            "FIC-ALPHA", d, 6 * 60 + 35, d, 7 * 60 + 25,
            start_choice="later",
        )
        _add_event(
            db, main_cal, "seed-morning-m3",
            "早间密会 C3｜07:15-08:00",
            "安全窗口内的重叠密会。",
            "FIC-ALPHA", d, 7 * 60 + 15, d, 8 * 60,
        )
        _add_event(
            db, main_cal, "seed-morning-m4",
            "早间密会 C4｜07:45-08:30",
            "与 C3 在 07:45-08:00 真实 UTC 交叠。",
            "FIC-ALPHA", d, 7 * 60 + 45, d, 8 * 60 + 30,
        )
        _add_event(
            db, main_cal, "seed-morning-m5",
            "早间密会 C5｜08:00-08:30（与 C3 首尾相接）",
            "起点 08:00 恰为 C3 终点：半开区间 end==start 不算交叠，可复用同一列。",
            "FIC-ALPHA", d, 8 * 60, d, 8 * 60 + 30,
        )

        # ---- 晚间密会组 ----
        _add_event(
            db, main_cal, "seed-evening-e1",
            "晚间密会 E1｜19:00-20:00",
            "晚间组第一列。",
            "FIC-ALPHA", d, 19 * 60, d, 20 * 60,
        )
        _add_event(
            db, main_cal, "seed-evening-e2",
            "晚间密会 E2｜19:30-20:30",
            "与 E1 在 19:30-20:00 交叠。",
            "FIC-ALPHA", d, 19 * 60 + 30, d, 20 * 60 + 30,
        )
        _add_event(
            db, main_cal, "seed-evening-e3",
            "晚间密会 E3｜20:00-21:00（与 E1 首尾相接）",
            "20:00 == E1 终点，不算交叠。",
            "FIC-ALPHA", d, 20 * 60, d, 21 * 60,
        )
        _add_event(
            db, main_cal, "seed-evening-e4",
            "晚间密会 E4｜20:15-21:30",
            "与 E2/E3 同时交叠，晚间组最大并发 3。",
            "FIC-ALPHA", d, 20 * 60 + 15, d, 21 * 60 + 30,
        )

        # ---- 跨午夜会 ----
        _add_event(
            db, main_cal, "seed-cross-midnight-x1",
            "跨午夜交接会 X1｜01-01 23:30 至 01-02 00:30",
            "应被本地日界切成两片，两片指向同一 uid；UTC [1350,1410)。",
            "FIC-ALPHA", d, 23 * 60 + 30, d2, 30,
        )

        # ---- 跨时区创作对照（Beta 创作，Alpha 投影）----
        _add_event(
            db, collab_cal, "seed-cross-zone-beta",
            "跨区同步 ZB1｜Beta 10:00-11:00（Alpha 视图为 05:00-06:00）",
            "创建时区 FIC-BETA(+420)，UTC [180,240)；显示区切到 FIC-ALPHA 时投影到墙钟 [300,360)。",
            "FIC-BETA", d, 10 * 60, d, 11 * 60,
        )

        # ---- 其他账号的演示事件 ----
        _add_event(
            db, bo_cal, "seed-bo-gamma-1",
            "Bo 的 Gamma 早会｜Gamma 09:00-10:00",
            "FIC-GAMMA(-300) 创作，UTC [840,900)；Alpha 投影为 15:00-16:00。",
            "FIC-GAMMA", d, 9 * 60, d, 10 * 60,
        )
        _add_event(
            db, bo_cal, "seed-bo-gamma-2",
            "Bo 的 Gamma 评审｜Gamma 10:30-11:30",
            "与上一场不重叠（间隔 30 分钟）。",
            "FIC-GAMMA", d, 10 * 60 + 30, d, 11 * 60 + 30,
        )
        _add_event(
            db, chen_cal, "seed-chen-delta-1",
            "Chen 的 Delta 站会｜Delta 09:00-09:30",
            "FIC-DELTA 在 UTC 600 跳变前偏移 0；UTC [540,570)。",
            "FIC-DELTA", d, 9 * 60, d, 9 * 60 + 30,
        )

        # ---- 运行当天的轻量今日事件（让默认视图非空；时间选在各偏移表安全窗）----
        today = date.today().isoformat()
        _add_event(
            db, main_cal, "seed-today--standup",
            "今日站会（本地 09:30-10:00）",
            "运行 seed 当天的演示事件，便于直接打开默认日视图。",
            "FIC-ALPHA", today, 9 * 60 + 30, today, 10 * 60,
        )
        _add_event(
            db, main_cal, "seed-today-review",
            "今日方案评审（本地 14:00-15:00）",
            "下午的单场会议。",
            "FIC-ALPHA", today, 14 * 60, today, 15 * 60,
        )
        _add_event(
            db, collab_cal, "seed-today-sync",
            "今日跨区同步（Beta 16:00-16:30）",
            "用 FIC-BETA 创作，切显示时区可看投影变化。",
            "FIC-BETA", today, 16 * 60, today, 16 * 60 + 30,
        )

        # ---- 共同空闲建议（feature-2）：授权/冻结忙闲/周稀疏忙段/跨午夜工作窗 ----
        sched_counts = seed_scheduling(db, ana, bo, chen)

        counts = {
            "users": db.query(User).count(),
            "calendars": db.query(Calendar).count(),
            "events": db.query(Event).count(),
            **sched_counts,
        }
        return counts
    finally:
        db.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="初始化/种子化多时区日历演示数据")
    parser.add_argument("--reset", action="store_true", help="删除演示账号后重建")
    args = parser.parse_args()
    counts = seed_all(reset=args.reset)
    print(f"[seed] 完成：{counts}")
    print(f"[seed] 测试账号：ana / bo / chen，密码均为 {DEMO_PASSWORD}")
    print(f"[seed] 固定场景日：{SPECIAL_DATE}（显示时区选 FIC-ALPHA）")
    print("[seed] 共同空闲场景：征询 seed-sched-weekly（2026-01-05 周）与 seed-sched-anchor-pending（端点规则）")


# ---------------------------------------------------------------------------
# 共同空闲建议种子（feature-2）
# ---------------------------------------------------------------------------

# 2026-01-05 是周一；搜索窗覆盖整周 [2026-01-05T00Z, 2026-01-12T00Z)
WEEK_START_UTC = 4 * 1440       # day_index("2026-01-05") = 4
WEEK_END_UTC = 11 * 1440        # day_index("2026-01-12") = 11
WEEKDAYS = ["2026-01-05", "2026-01-06", "2026-01-07", "2026-01-08", "2026-01-09"]


def _get_or_create_grant(db, seed_key: str, grantor_id: int, grantee_id: int) -> BusyGrant:
    g = db.scalar(select(BusyGrant).where(BusyGrant.seed_key == seed_key))
    if g is None:
        g = BusyGrant(
            grantor_id=grantor_id, grantee_id=grantee_id, status="active", seed_key=seed_key
        )
        db.add(g)
        db.commit()
        db.refresh(g)
    return g


def _seed_busy_owner(
    db,
    owner: User,
    *,
    revision: int,
    coverage: tuple[int, int],
    blocks: list[tuple[str, int, int]],
) -> int:
    """写入某同事的冻结忙闲状态与一周稀疏忙段（无标题）。返回忙段数。"""
    state = db.get(BusyState, owner.id)
    if state is None:
        state = BusyState(owner_id=owner.id, revision=revision)
        db.add(state)
    state.revision = revision
    state.coverage_start_utc_min, state.coverage_end_utc_min = coverage
    db.commit()
    n = 0
    for key, s, e in blocks:
        existing = db.scalar(select(BusyBlock).where(BusyBlock.seed_key == key))
        if existing is None:
            db.add(BusyBlock(owner_id=owner.id, segment_key=key,
                             start_utc_min=s, end_utc_min=e, seed_key=key))
            n += 1
    db.commit()
    return n


def _resolve_participant_work(db, table, p: SchedParticipant) -> None:
    """按引擎把参与者本地工作区间解析为已确认 UTC 窗并回写状态（种子用）。"""
    zone = tz.get_zone(table, p.source_zone_id)
    specs = json.loads(p.work_spec_json)
    windows: list[tuple[int, int]] = []
    issues: list[dict] = []
    pending = False
    for spec in specs:
        resolved = sched_engine.resolve_work_interval(table, zone, spec)
        if resolved["status"] == "pending_verification":
            pending = True
            issues.extend(resolved["issues"])
        else:
            windows.append(tuple(resolved["window_utc"]))  # type: ignore[arg-type]
    merged = sched_engine.merge_windows(windows)
    p.work_status = "pending_verification" if pending or not merged else "confirmed"
    p.work_windows_json = json.dumps([list(w) for w in merged])
    p.work_issues_json = json.dumps(issues, ensure_ascii=False)


def _get_or_create_sched_request(db, *, seed_key: str, organizer: User, **kwargs) -> SchedRequest:
    req = db.scalar(select(SchedRequest).where(SchedRequest.seed_key == seed_key))
    if req is not None:
        return req
    req = SchedRequest(seed_key=seed_key, organizer_id=organizer.id, **kwargs["config"])
    db.add(req)
    db.flush()
    table = tz.load_table()
    for idx, pin in enumerate(kwargs["participants"], start=1):
        p = SchedParticipant(
            request_id=req.id,
            user_id=pin.get("user_id"),
            grant_id=pin.get("grant_id"),
            client_key=pin.get("client_key", f"p{idx}"),
            label=pin["label"],
            source_zone_id=pin["source_zone_id"],
            work_spec_json=json.dumps(pin["work_intervals"], ensure_ascii=False),
            penalty_table_json=json.dumps(pin.get("penalty_table", []), ensure_ascii=False),
        )
        db.add(p)
        db.flush()
        _resolve_participant_work(db, table, p)
    db.commit()
    db.refresh(req)
    return req


def seed_scheduling(db, ana: User, bo: User, chen: User) -> dict[str, int]:
    """写入共同空闲建议的全套演示数据（幂等）。"""
    g_bo = _get_or_create_grant(db, "seed-grant-bo-ana", bo.id, ana.id)
    g_chen = _get_or_create_grant(db, "seed-grant-chen-ana", chen.id, ana.id)

    # Bo：FIC-GAMMA 恒定 -300；工作日 09:00-18:00 本地 => UTC [di*1440+840, di*1440+1380)；
    # 周六 10:00-16:00 本地 => UTC [13860,14220)（落在忙闲覆盖之外，制造部分覆盖未知）。
    bo_blocks = [
        ("seed-busy-bo-1", 6660, 6840),   # 01-05 11:00-14:00 UTC（他的工作日窗内）
        ("seed-busy-bo-2", 6960, 7020),   # 01-05 16:00-17:00
        ("seed-busy-bo-3", 8100, 8220),   # 01-06
        ("seed-busy-bo-4", 9600, 9720),   # 01-07
        ("seed-busy-bo-5", 11040, 11100), # 01-08
        ("seed-busy-bo-6", 12420, 12600), # 01-09
    ]
    bo_busy_n = _seed_busy_owner(
        db, bo, revision=9, coverage=(WEEK_START_UTC, 9 * 1440), blocks=bo_blocks
    )

    # Chen：FIC-DELTA 在 2026-01-01 UTC1200 后偏移为 0，本地==UTC；
    # 工作日 09-18，另加周二 22:00 -> 周三 06:00 跨午夜夜班（拆到相邻日期），
    # 周六 10:00-17:00；忙闲覆盖整周。
    chen_blocks = [
        ("seed-busy-chen-1", 6420, 6540),   # 01-05 11:00-12:00
        ("seed-busy-chen-2", 7800, 7920),   # 01-06 10:00-11:00
        ("seed-busy-chen-3", 8700, 8820),  # 01-07 01:00-03:00（跨午夜夜班窗内）
        ("seed-busy-chen-4", 10740, 10860), # 01-08
        ("seed-busy-chen-5", 12180, 12300), # 01-09
    ]
    chen_busy_n = _seed_busy_owner(
        db, chen, revision=5, coverage=(WEEK_START_UTC, WEEK_END_UTC), blocks=chen_blocks
    )

    bo_work = [
        {"start_date": d, "start_min": 9 * 60, "end_min": 18 * 60} for d in WEEKDAYS
    ]
    bo_work.append({"start_date": "2026-01-10", "start_min": 10 * 60, "end_min": 16 * 60})
    bo_penalty = [
        {"start_min": 0, "end_min": 540, "penalty": 10},
        {"start_min": 540, "end_min": 600, "penalty": 3},
        {"start_min": 600, "end_min": 1020, "penalty": 0},
        {"start_min": 1020, "end_min": 1080, "penalty": 4},
        {"start_min": 1080, "end_min": 1440, "penalty": 10},
    ]

    chen_work = [
        {"start_date": d, "start_min": 9 * 60, "end_min": 18 * 60} for d in WEEKDAYS
    ]
    chen_work.append(
        {"start_date": "2026-01-06", "start_min": 22 * 60,
         "end_date": "2026-01-07", "end_min": 6 * 60}
    )  # 跨午夜夜班：本地 周二22:00 -> 周三06:00 => UTC [8520,9000)
    chen_work.append({"start_date": "2026-01-10", "start_min": 10 * 60, "end_min": 17 * 60})
    chen_penalty = [
        {"start_min": 0, "end_min": 360, "penalty": 8},
        {"start_min": 360, "end_min": 540, "penalty": 6},
        {"start_min": 540, "end_min": 1020, "penalty": 0},
        {"start_min": 1020, "end_min": 1320, "penalty": 3},
        {"start_min": 1320, "end_min": 1440, "penalty": 5},
    ]

    _get_or_create_sched_request(
        db,
        seed_key="seed-sched-weekly",
        organizer=ana,
        config={
            "title": "【种子】下周跨区一小时共同空闲（2026-01-05 周）",
            "search_start_utc_min": WEEK_START_UTC,
            "search_end_utc_min": WEEK_END_UTC,
            "duration_min": 60,
            "grid_min": 15,
            "top_n": 8,
            "require_full_coverage": False,
        },
        participants=[
            {
                "client_key": "bo",
                "user_id": bo.id,
                "grant_id": g_bo.id,
                "label": "Bo（Gamma UTC-5，工作日 + 周六半天）",
                "source_zone_id": "FIC-GAMMA",
                "work_intervals": bo_work,
                "penalty_table": bo_penalty,
            },
            {
                "client_key": "chen",
                "user_id": chen.id,
                "grant_id": g_chen.id,
                "label": "Chen（Delta，含跨午夜夜班）",
                "source_zone_id": "FIC-DELTA",
                "work_intervals": chen_work,
                "penalty_table": chen_penalty,
            },
        ],
    )

    # 端点规则演示：同一征询里三位「路标同事」，分别覆盖零解端点 / 两解未选 / 两解选早。
    _get_or_create_sched_request(
        db,
        seed_key="seed-sched-anchor-pending",
        organizer=ana,
        config={
            "title": "【种子】工作窗端点规则演示（零解待核 / 两解选策略）",
            "search_start_utc_min": 0,
            "search_end_utc_min": 2 * 1440,
            "duration_min": 30,
            "grid_min": 15,
            "top_n": 10,
            "require_full_coverage": False,
        },
        participants=[
            {
                "client_key": "gap-endpoint",
                "label": "路标同事·零解端点（03:30 落在空缺）",
                "source_zone_id": "FIC-ALPHA",
                "work_intervals": [
                    {"start_date": SPECIAL_DATE, "start_min": 3 * 60 + 30, "end_min": 10 * 60}
                ],
                "penalty_table": [],
            },
            {
                "client_key": "fold-unset",
                "label": "路标同事·两解未给策略（06:00 重复）",
                "source_zone_id": "FIC-ALPHA",
                "work_intervals": [
                    {"start_date": SPECIAL_DATE, "start_min": 6 * 60, "end_min": 10 * 60}
                ],
                "penalty_table": [],
            },
            {
                "client_key": "fold-earlier",
                "label": "路标同事·两解明确选早一次",
                "source_zone_id": "FIC-ALPHA",
                "work_intervals": [
                    {"start_date": SPECIAL_DATE, "start_min": 6 * 60, "end_min": 10 * 60,
                     "start_choice": "earlier"}
                ],
                "penalty_table": [],
            },
        ],
    )

    return {
        "busy_grants": 2,
        "busy_blocks_seed": 11,
        "sched_requests": 2,
        "sched_participants": 5,
    }


if __name__ == "__main__":
    main()
