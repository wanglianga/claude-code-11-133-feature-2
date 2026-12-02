"""共同空闲建议（feature-2）测试：纯引擎锚点 + API 全流程 + 隐私/撤回。"""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import scheduling as sch
from app import tzengine as tz
from app.database import SessionLocal
from app.models import SchedRequest, User
from app.schemas import SchedSuggestBody
from app import scheduling_service as ssvc
from app.seed import seed_all


TABLE = tz.load_table()
ALPHA = tz.get_zone(TABLE, "FIC-ALPHA")
BETA = tz.get_zone(TABLE, "FIC-BETA")
GAMMA = tz.get_zone(TABLE, "FIC-GAMMA")
DELTA = tz.get_zone(TABLE, "FIC-DELTA")


# ---------------------------------------------------------------------------
# 纯引擎：题目 A/B 例子与排名/边界
# ---------------------------------------------------------------------------

def _ab_persons(pen_a=None, pen_b=None):
    ra = sch.resolve_work_interval(
        TABLE, BETA, {"start_date": "2026-01-01", "start_min": 420, "end_min": 540}
    )  # Beta +420 本地 07:00-09:00 -> UTC [0,120)
    rb = sch.resolve_work_interval(
        TABLE, GAMMA, {"start_date": "2025-12-31", "start_min": 1170, "end_min": 1230}
    )  # Gamma -300 本地 19:30-20:30（前一日期）-> UTC [30,90)
    assert ra["window_utc"] == [0, 120]
    assert rb["window_utc"] == [30, 90]
    return [
        sch.PersonInput("A", "A", BETA, sch.merge_windows([ra["window_utc"]]),
                        sch.parse_penalty_table(pen_a or [])),
        sch.PersonInput("B", "B", GAMMA, sch.merge_windows([rb["window_utc"]]),
                        sch.parse_penalty_table(pen_b or [])),
    ]


def test_example_ab_candidates_are_30_45_60():
    res = sch.enumerate_candidates(
        search_start_utc=0, search_end_utc=120, duration_min=30, grid_min=15,
        persons=_ab_persons(),
    )
    assert [c["start_utc_min"] for c in res["candidates"]] == [30, 45, 60]
    assert res["total_valid"] == 3
    # 开始 75 的会议 [75,105) 越 B 终点 90，被拒；网格点 0/15 越 A/B 起点
    assert res["stats"]["rejected_outside_work"] == 4  # 0,15,75,90


def test_endpoint_touching_allowed():
    # A 窗 [0,60)（UTC 坐标直接构造），会议 30、网格 15：
    # 起点 30 -> [30,60) 终点恰接工作窗终点，半开包含允许。
    persons = [sch.PersonInput("A", "A", BETA, [(0, 60)], [])]
    res = sch.enumerate_candidates(
        search_start_utc=0, search_end_utc=60, duration_min=30, grid_min=15, persons=persons
    )
    assert [c["start_utc_min"] for c in res["candidates"]] == [0, 15, 30]


def test_busy_half_open_touch_allowed():
    persons = [sch.PersonInput(
        "A", "A", BETA, [(0, 200)], [],
        busy=[("b1", 60, 90)],  # 忙段 [60,90)：候选起点 30 的会议 [30,60) 端点相接允许；
    )]
    res = sch.enumerate_candidates(
        search_start_utc=0, search_end_utc=120, duration_min=30, grid_min=15, persons=persons
    )
    starts = [c["start_utc_min"] for c in res["candidates"]]
    assert 30 in starts          # [30,60) 与忙段 [60,90) 仅端点相接
    assert 45 not in starts      # [45,75) 与 [60,90) 交叠
    assert 90 in starts          # [90,120) 起点恰为忙段终点


def test_penalty_ranking_uses_each_persons_own_local_minute():
    # A(Beta) 本地开始分钟：s=30/45/60 -> 450/465/480
    pen_a = [
        {"start_min": 0, "end_min": 460, "penalty": 0},
        {"start_min": 460, "end_min": 470, "penalty": 4},   # 仅命中 465
        {"start_min": 470, "end_min": 1440, "penalty": 0},
    ]
    # B(Gamma) 当日分钟：s=30/45/60 -> 前一日 1170/1185/1200
    pen_b = [
        {"start_min": 0, "end_min": 1190, "penalty": 0},
        {"start_min": 1190, "end_min": 1440, "penalty": 2},  # 命中 1200
    ]
    res = sch.enumerate_candidates(
        search_start_utc=0, search_end_utc=120, duration_min=30, grid_min=15,
        persons=_ab_persons(pen_a, pen_b),
    )
    # 罚分总和：30->0, 60->2, 45->4 => 排序 30,60,45（同分再按 UTC 起点）
    assert [(c["start_utc_min"], c["penalty_total"]) for c in res["candidates"]] == [
        (30, 0), (60, 2), (45, 4)
    ]
    by_start = {c["start_utc_min"]: c for c in res["candidates"]}
    p45_a = next(p for p in by_start[45]["persons"] if p["key"] == "A")
    p60_b = next(p for p in by_start[60]["persons"] if p["key"] == "B")
    assert p45_a["local_minute_of_day"] == 465 and p45_a["penalty"] == 4
    assert p60_b["local_minute_of_day"] == 1200 and p60_b["penalty"] == 2


def test_cross_midnight_work_window_split_and_utc():
    res = sch.resolve_work_interval(
        TABLE, DELTA,
        {"start_date": "2026-01-06", "start_min": 22 * 60,
         "end_date": "2026-01-07", "end_min": 6 * 60},
    )
    assert res["status"] == "confirmed"
    assert res["window_utc"] == [8520, 9000]  # Delta 此时偏移 0
    assert res["normalized"]["crosses_midnight"] is True
    assert len(res["normalized"]["pieces"]) == 2


def test_zero_and_two_solution_endpoints_mark_pending():
    gap = sch.resolve_work_interval(
        TABLE, ALPHA, {"start_date": "2026-01-01", "start_min": 210, "end_min": 600}
    )
    assert gap["status"] == "pending_verification" and gap["window_utc"] is None
    assert gap["issues"][0]["code"] == "ENDPOINT_NONEXISTENT"

    fold = sch.resolve_work_interval(
        TABLE, ALPHA, {"start_date": "2026-01-01", "start_min": 360, "end_min": 600}
    )
    assert fold["status"] == "pending_verification"
    assert fold["issues"][0]["code"] == "ENDPOINT_AMBIGUOUS"
    assert [c["utc_min"] for c in fold["issues"][0]["candidates"]] == [240, 300]

    early = sch.resolve_work_interval(
        TABLE, ALPHA, {"start_date": "2026-01-01", "start_min": 360, "end_min": 600,
                       "start_choice": "earlier"}
    )
    later = sch.resolve_work_interval(
        TABLE, ALPHA, {"start_date": "2026-01-01", "start_min": 360, "end_min": 600,
                       "start_choice": "later"}
    )
    assert early["window_utc"] == [240, 540]
    assert later["window_utc"] == [300, 540]  # 不自动取并集、不拉长


def test_partial_coverage_flags_unknown_and_strict_mode_rejects():
    persons = [sch.PersonInput(
        "A", "A", BETA, [(0, 1000)], [], coverage=(0, 60),
    )]
    loose = sch.enumerate_candidates(
        search_start_utc=0, search_end_utc=120, duration_min=30, grid_min=15, persons=persons
    )
    # 起点 0/15/30 的会议完全在覆盖 [0,60)；45 起 [45,75) 越覆盖 -> unknown 标记
    flags = {c["start_utc_min"]: c["coverage_unknown"] for c in loose["candidates"]}
    assert flags[0] is False and flags[30] is False and flags[45] is True
    strict = sch.enumerate_candidates(
        search_start_utc=0, search_end_utc=120, duration_min=30, grid_min=15,
        persons=persons, require_full_coverage=True,
    )
    assert [c["start_utc_min"] for c in strict["candidates"]] == [0, 15, 30]


def test_invalid_params_raise():
    with pytest.raises(sch.SchedulingError):
        sch.enumerate_candidates(search_start_utc=10, search_end_utc=5, duration_min=30,
                                grid_min=15, persons=_ab_persons())
    with pytest.raises(sch.SchedulingError):
        sch.parse_penalty_table([{"start_min": 100, "end_min": 50, "penalty": 1}])
    with pytest.raises(sch.SchedulingError):
        sch.parse_penalty_table([
            {"start_min": 0, "end_min": 100, "penalty": 1},
            {"start_min": 50, "end_min": 200, "penalty": 1},
        ])


# ---------------------------------------------------------------------------
# API 全流程
# ---------------------------------------------------------------------------

def _register(client: TestClient, username: str, display: str, password: str = "test123456"):
    r = client.post("/api/auth/register", json={
        "username": username, "display_name": display, "password": password})
    assert r.status_code == 200, r.text
    data = r.json()
    return data["user"], {"Authorization": f"Bearer {data['token']}"}


def _ab_request_body(*, grant_id=None, user_id=None, title="AB 教学示例"):
    return {
        "title": title,
        "search_start_utc_min": 0,
        "search_end_utc_min": 120,
        "duration_min": 30,
        "grid_min": 15,
        "top_n": 10,
        "participants": [
            {"client_key": "A", "label": "A", "source_zone_id": "FIC-BETA",
             "user_id": user_id, "grant_id": grant_id,
             "work_intervals": [{"start_date": "2026-01-01", "start_min": 420, "end_min": 540}],
             "penalty_table": []},
            {"client_key": "B", "label": "B", "source_zone_id": "FIC-GAMMA",
             "work_intervals": [{"start_date": "2025-12-31", "start_min": 1170, "end_min": 1230}],
             "penalty_table": []},
        ],
    }


def test_api_ab_example_and_suggestion_cache(client: TestClient, auth_client):
    _c, headers, _cal = auth_client
    r = client.post("/api/scheduling/requests", headers=headers, json=_ab_request_body())
    assert r.status_code == 201, r.text
    rid = r.json()["request"]["id"]
    r = client.post(f"/api/scheduling/requests/{rid}/suggest", headers=headers, json={})
    assert r.status_code == 200, r.text
    res = r.json()
    assert [c["start_utc_min"] for c in res["candidates"]] == [30, 45, 60]
    sid = res["suggestion_id"]
    q = client.get(f"/api/scheduling/suggestions/{sid}", headers=headers)
    assert q.status_code == 200
    assert [c["start_utc_min"] for c in q.json()["result"]["candidates"]] == [30, 45, 60]
    # 本地时间按各人源时区回显（候选人员明细 key 为内部 p<id>，用 label 取）
    c30 = res["candidates"][0]
    locals_ = {p["label"]: p["local_label"] for p in c30["persons"]}
    assert locals_["A"] == "2026-01-01 07:30"
    assert locals_["B"] == "2025-12-31 19:30"


def test_api_draft_revalidate_new_busy_blocks_then_create(client: TestClient, auth_client):
    _c, headers, cal_id = auth_client
    col, col_h = _register(client, "colleague", "同事 Col")
    # Col 授权给 tester
    r = client.post("/api/scheduling/grants", headers=col_h,
                    json={"grantee_username": "tester"})
    assert r.status_code == 201, r.text
    gid = r.json()["grant"]["id"]
    # Col 设置宽覆盖（初始修订 1）
    r = client.put("/api/scheduling/busy-coverage", headers=col_h,
                    json={"coverage_start_utc_min": 0, "coverage_end_utc_min": 100000})
    assert r.status_code == 200 and r.json()["revision"] == 1
    # 用单参与者 A（Beta [0,120)）+ 授权，选 s=45 -> 会议 [45,75)
    body = {
        "title": "复核流程示例", "search_start_utc_min": 0, "search_end_utc_min": 120,
        "duration_min": 30, "grid_min": 15, "top_n": 10,
        "participants": [{
            "client_key": "A", "label": "Col", "source_zone_id": "FIC-BETA",
            "user_id": col["id"], "grant_id": gid,
            "work_intervals": [{"start_date": "2026-01-01", "start_min": 420, "end_min": 540}],
            "penalty_table": []}],
    }
    rid = client.post("/api/scheduling/requests", headers=headers, json=body).json()["request"]["id"]
    sug = client.post(f"/api/scheduling/requests/{rid}/suggest", headers=headers, json={}).json()
    sid = sug["suggestion_id"]
    assert 45 in [c["start_utc_min"] for c in sug["candidates"]]

    d = client.post("/api/scheduling/drafts", headers=headers, json={
        "suggestion_id": sid, "start_utc_min": 45,
        "title": "验证邀请草稿", "calendar_id": cal_id}).json()["draft"]
    did = d["id"]
    assert d["start_utc_min"] == 45 and d["end_utc_min"] == 75 and d["status"] == "draft"

    # 首次复核通过，修订一致
    rv = client.post(f"/api/scheduling/drafts/{did}/revalidate", headers=headers).json()
    assert rv["revalidation"]["ok"] is True
    assert rv["revalidation"]["checks"][0]["revision_changed"] is False

    # 提交前 Col 新增一条与候选完全重叠的忙会（冻结修订 +1）
    r = client.post("/api/scheduling/busy-blocks", headers=col_h,
                    json={"start_utc_min": 45, "end_utc_min": 75, "segment_key": "test-new-busy"})
    assert r.status_code == 201 and r.json()["revision"] == 2

    rv = client.post(f"/api/scheduling/drafts/{did}/revalidate", headers=headers).json()
    rep = rv["revalidation"]
    assert rep["ok"] is False and rep["revision_changed_any"] is True
    chk = rep["checks"][0]
    assert chk["state"] == "busy_segment_conflict"
    assert [s["segment_key"] for s in chk["overlapping_segments"]] == ["test-new-busy"]
    assert chk["overlapping_segments"][0]["start_utc_min"] == 45

    # 正式创建被拒（409 + 失效详情），且组织者日历没有新事件
    r = client.post(f"/api/scheduling/drafts/{did}/create-event", headers=headers, json={})
    assert r.status_code == 409
    assert r.json()["detail"]["error"] == "DRAFT_REVALIDATION_FAILED"
    assert r.json()["detail"]["revalidation"]["ok"] is False
    evs = client.get("/api/events", headers=headers).json()["events"]
    assert evs == []
    # 绝不在 Col 日历写事件
    col_evs = client.get("/api/events", headers=col_h).json()["events"]
    assert col_evs == []

    # 删除新增忙段后复核通过，正式创建成功（只写组织者日历）
    assert client.delete("/api/scheduling/busy-blocks/test-new-busy", headers=col_h).status_code == 200
    rv = client.post(f"/api/scheduling/drafts/{did}/revalidate", headers=headers).json()
    assert rv["revalidation"]["ok"] is True  # 修订虽变但无冲突
    r = client.post(f"/api/scheduling/drafts/{did}/create-event", headers=headers, json={})
    assert r.status_code == 201, r.text
    created = r.json()
    assert created["event"]["start_utc_min"] == 45 and created["event"]["end_utc_min"] == 75
    assert created["draft"]["status"] == "created" and created["draft"]["event_uid"] == created["event"]["uid"]
    assert len(client.get("/api/events", headers=headers).json()["events"]) == 1
    assert client.get("/api/events", headers=col_h).json()["events"] == []


def test_revocation_cancels_cache_and_keeps_draft_without_busy_content(
        client: TestClient, auth_client):
    _c, headers, cal_id = auth_client
    col, col_h = _register(client, "revoker", "Revoker")
    gid = client.post("/api/scheduling/grants", headers=col_h,
                      json={"grantee_username": "tester"}).json()["grant"]["id"]
    client.put("/api/scheduling/busy-coverage", headers=col_h,
               json={"coverage_start_utc_min": 0, "coverage_end_utc_min": 100000})
    client.post("/api/scheduling/busy-blocks", headers=col_h,
                json={"start_utc_min": 10, "end_utc_min": 20, "segment_key": "revoke-secret-busy"})
    body = _ab_request_body(title="撤回测试")
    body["participants"][0].update({"user_id": col["id"], "grant_id": gid})
    # A 参与者换成 Col 的 Beta 窗（与 B 共存也可）；直接用 AB 两个，A 挂授权
    rid = client.post("/api/scheduling/requests", headers=headers, json=body).json()["request"]["id"]
    sid = client.post(f"/api/scheduling/requests/{rid}/suggest", headers=headers, json={}).json()["suggestion_id"]
    did = client.post("/api/scheduling/drafts", headers=headers, json={
        "suggestion_id": sid, "start_utc_min": 30,
        "title": "组织者自填的草稿标题-保留", "calendar_id": cal_id}).json()["draft"]["id"]

    # 授权人撤回
    r = client.post(f"/api/scheduling/grants/{gid}/revoke", headers=col_h)
    assert r.status_code == 200 and r.json()["deleted_suggestion_caches"] >= 1

    # 建议缓存被清除、重新建议被拒、忙闲接口 403
    assert client.get(f"/api/scheduling/suggestions/{sid}", headers=headers).status_code == 404
    rs = client.post(f"/api/scheduling/requests/{rid}/suggest", headers=headers, json={})
    assert rs.status_code == 403 and rs.json()["detail"]["error"] == "GRANT_REVOKED"
    assert client.get(f"/api/scheduling/busy-free/{col['id']}", headers=headers).status_code == 403

    # 草稿仍在，保留组织者自填信息，且响应不含任何他人忙段内容
    rd = client.get(f"/api/scheduling/drafts/{did}", headers=headers)
    assert rd.status_code == 200
    text = rd.text
    assert "组织者自填的草稿标题-保留" in text
    assert "revoke-secret-busy" not in text and "busy_intervals" not in text


def test_busy_free_feed_privacy_and_authorization(client: TestClient, auth_client):
    _c, headers, _cal = auth_client
    col, col_h = _register(client, "privcol", "Privacy Col")
    gid = client.post("/api/scheduling/grants", headers=col_h,
                      json={"grantee_username": "tester"}).json()["grant"]["id"]
    client.post("/api/scheduling/busy-blocks", headers=col_h,
                json={"start_utc_min": 100, "end_utc_min": 160, "segment_key": "priv-seg-1"})
    # 未授权陌生人
    stranger, s_h = _register(client, "stranger", "Stranger")
    r = client.get(f"/api/scheduling/busy-free/{col['id']}", headers=s_h)
    assert r.status_code == 403 and r.json()["detail"]["error"] == "BUSY_FORBIDDEN"
    # 授权组织者可读：只有区间/修订/覆盖，无标题字段
    r = client.get(f"/api/scheduling/busy-free/{col['id']}", headers=headers)
    assert r.status_code == 200, r.text
    feed = r.json()
    assert set(feed.keys()) >= {"owner", "revision", "coverage_start_utc_min",
                                "coverage_end_utc_min", "intervals"}
    # 递归检查响应中不存在任何标题/描述/事件字段（隐私最小化）
    banned_keys = {"title", "description", "event_uid", "calendar_id", "summary"}

    def _walk(obj):
        if isinstance(obj, dict):
            assert not (banned_keys & set(obj.keys())), f"泄露字段: {banned_keys & set(obj.keys())}"
            for v in obj.values():
                _walk(v)
        elif isinstance(obj, list):
            for v in obj:
                _walk(v)

    _walk(feed)
    seg = feed["intervals"][0]
    assert set(seg.keys()) == {"segment_key", "start_utc_min", "end_utc_min"}
    assert seg == {"segment_key": "priv-seg-1", "start_utc_min": 100, "end_utc_min": 160}
    # 所有者本人也可读
    assert client.get(f"/api/scheduling/busy-free/{col['id']}", headers=col_h).status_code == 200
    # 授权列表对双方可见
    gl = client.get("/api/scheduling/grants", headers=headers).json()["grants"]
    assert any(g["id"] == gid and g["status"] == "active" for g in gl)


def test_endpoint_rules_request_and_empty_suggestions(client: TestClient, auth_client):
    _c, headers, _cal = auth_client
    body = {
        "title": "端点规则", "search_start_utc_min": 0, "search_end_utc_min": 2880,
        "duration_min": 30, "grid_min": 15,
        "participants": [
            {"label": "gap", "source_zone_id": "FIC-ALPHA",
             "work_intervals": [{"start_date": "2026-01-01", "start_min": 210, "end_min": 600}]},
            {"label": "fold", "source_zone_id": "FIC-ALPHA",
             "work_intervals": [{"start_date": "2026-01-01", "start_min": 360, "end_min": 600}]},
            {"label": "fold-earlier", "source_zone_id": "FIC-ALPHA",
             "work_intervals": [{"start_date": "2026-01-01", "start_min": 360, "end_min": 600,
                                 "start_choice": "earlier"}]},
        ],
    }
    rid = client.post("/api/scheduling/requests", headers=headers, json=body).json()["request"]["id"]
    req = client.get(f"/api/scheduling/requests/{rid}", headers=headers).json()["request"]
    statuses = {p["label"]: p["work_status"] for p in req["participants"]}
    assert statuses == {"gap": "pending_verification", "fold": "pending_verification",
                        "fold-earlier": "confirmed"}
    fold_p = next(p for p in req["participants"] if p["label"] == "fold")
    assert fold_p["work_issues"][0]["code"] == "ENDPOINT_AMBIGUOUS"
    assert [c["utc_min"] for c in fold_p["work_issues"][0]["candidates"]] == [240, 300]
    res = client.post(f"/api/scheduling/requests/{rid}/suggest", headers=headers, json={}).json()
    assert res["candidates"] == [] and res["total_valid"] == 0
    codes = {w["label"]: [i["code"] for i in w["issues"]] for w in res["work"]}
    assert codes["gap"] == ["ENDPOINT_NONEXISTENT"]
    assert codes["fold"] == ["ENDPOINT_AMBIGUOUS"]


def test_validation_and_isolation(client: TestClient, auth_client):
    _c, headers, _cal = auth_client
    # 搜索窗非法（起点晚于终点）
    r = client.post("/api/scheduling/requests", headers=headers, json=_ab_request_body(
        title="bad-window") | {"search_start_utc_min": 100, "search_end_utc_min": 10})
    assert r.status_code == 422 and r.json()["detail"]["error"] == "SEARCH_WINDOW_INVALID"
    # 罚分表重叠
    body = _ab_request_body(title="bad-penalty")
    body["participants"][0]["penalty_table"] = [
        {"start_min": 0, "end_min": 100, "penalty": 1},
        {"start_min": 50, "end_min": 200, "penalty": 2}]
    r = client.post("/api/scheduling/requests", headers=headers, json=body)
    assert r.status_code == 422 and r.json()["detail"]["error"] == "PENALTY_TABLE_INVALID"
    # 未知时区
    body = _ab_request_body(title="bad-zone")
    body["participants"][0]["source_zone_id"] = "FIC-NOPE"
    assert client.post("/api/scheduling/requests", headers=headers, json=body).status_code == 400
    # 网格 0 被 pydantic 拒绝
    body = _ab_request_body(title="bad-grid") | {"grid_min": 0}
    assert client.post("/api/scheduling/requests", headers=headers, json=body).status_code == 422

    # 跨账号隔离：另一个用户看不到 tester 的征询/草稿
    other, other_h = _register(client, "otheruser", "Other")
    rid = client.post("/api/scheduling/requests", headers=headers,
                      json=_ab_request_body(title="isolation")).json()["request"]["id"]
    assert client.get(f"/api/scheduling/requests/{rid}", headers=other_h).status_code == 404
    assert client.post(f"/api/scheduling/requests/{rid}/suggest", headers=other_h,
                       json={}).status_code == 404
    assert client.get("/api/scheduling/requests", headers=other_h).json()["requests"] == []


# ---------------------------------------------------------------------------
# 种子场景一致性（一周稀疏忙段 + 跨午夜 + 部分覆盖）
# ---------------------------------------------------------------------------

def test_seed_scheduling_weekly_scenario():
    counts = seed_all(reset=True)
    assert counts["users"] == 3 and counts["events"] == 19
    db = SessionLocal()
    try:
        ana = db.scalar(select(User).where(User.username == "ana"))
        req = db.scalar(select(SchedRequest).where(SchedRequest.seed_key == "seed-sched-weekly"))
        assert req is not None
        res = ssvc.build_suggestion(db, ana, req, SchedSuggestBody(top_n=50))
        starts = [c["start_utc_min"] for c in res["candidates"]]
        assert 30 not in starts  # 种子周坐标与教学例不同；仅做结构断言
        # 存在覆盖未知的周六候选（Bo 覆盖终于 12960，周六共同窗 [13860,13980)）
        unknown = [c for c in res["candidates"] if c["coverage_unknown"]]
        assert {c["start_utc_min"] for c in unknown} == {13860, 13875, 13890, 13905, 13920}
        # 不变量：每个候选都落在所有人确认窗内且不撞忙段
        for c in res["candidates"]:
            s, e = c["start_utc_min"], c["end_utc_min"]
            for p in c["persons"]:
                assert p["work_window_hit_utc"] is not None
                assert p["busy_overlaps"] == []
        # 跨午夜夜班窗 [8520,9000) 确实产出过候选（起点 8520 等），且罚分按 Chen 本地分钟
        assert 8520 in starts
        c8520 = next(c for c in res["candidates"] if c["start_utc_min"] == 8520)
        chen = next(p for p in c8520["persons"] if p["label"].startswith("Chen"))
        assert chen["local_label"] == "2026-01-06 22:00" and chen["penalty"] == 5
        # 锚点待核征询：0 候选 + 三类问题
        anchor = db.scalar(select(SchedRequest).where(
            SchedRequest.seed_key == "seed-sched-anchor-pending"))
        ares = ssvc.build_suggestion(db, ana, anchor, SchedSuggestBody())
        assert ares["candidates"] == []
        codes = sorted(i["code"] for w in ares["work"] for i in w["issues"])
        assert codes == ["ENDPOINT_AMBIGUOUS", "ENDPOINT_NONEXISTENT"]
    finally:
        db.close()
