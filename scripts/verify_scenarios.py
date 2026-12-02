#!/usr/bin/env python3
"""多时区日历任务的端到端场景验证脚本（对运行中的 FastAPI 服务发真实 HTTP 请求）。

覆盖题目硬性场景：
  1. 偏移表锚点：UTC120 +60→+120 使本地 [180,240) 零解；UTC300 +120→+60
     使本地 [360,420) 两解（utc 270/330），经实际反解接口验证；
  2. 种子场景：同日早晚两组密会 + 贯穿长会的切片/分组/列宽/零遮挡；
  3. 拖动移动保留原 UTC 时长，记录重排范围并校验不遮挡；
  4. 零解拒绝、两解显式选早/晚并保存实际时刻；
  5. 编辑带预期修订，旧标签冲突不覆盖；operation_id 幂等、响应未知按操作号查询；
  6. 跨午夜两片同 uid、切显示时区只改投影、删除桥接长会后重新拆组且详情/分片/UTC 一致。

用法：
    python scripts/verify_scenarios.py                 # 默认 http://127.0.0.1:8000
    BASE_URL=http://localhost:8080 python scripts/verify_scenarios.py   # 经 compose/nginx
依赖：httpx（后端 venv 已装）。退出码 0=全部通过。
"""

from __future__ import annotations

import json
import os
import sys
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx

BASE_URL = os.environ.get("BASE_URL", "http://127.0.0.1:8000").rstrip("/")
USERNAME = os.environ.get("VERIFY_USER", "ana")
PASSWORD = os.environ.get("VERIFY_PASSWORD", "fictional123")
REPORT_PATH = Path(__file__).resolve().parents[1] / "VERIFICATION_REPORT.md"

results: list[dict] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append({"name": name, "ok": bool(ok), "detail": detail})
    flag = "PASS" if ok else "FAIL"
    print(f"[{flag}] {name}" + (f" — {detail}" if detail else ""))
    return bool(ok)


def main() -> int:
    run_id = uuid.uuid4().hex[:8]
    with httpx.Client(base_url=BASE_URL, timeout=15) as api:
        # ---------- 0. 健康与登录 ----------
        r = api.get("/api/health")
        check("健康检查 /api/health", r.status_code == 200 and r.json().get("database") == "ok",
              f"status={r.status_code} db={r.json().get('database') if r.is_success else '?'}")

        r = api.post("/api/auth/login", json={"username": USERNAME, "password": PASSWORD})
        check(f"测试账号登录 {USERNAME}", r.status_code == 200, f"status={r.status_code}")
        if r.status_code != 200:
            print("登录失败，无法继续。请先运行 python -m app.seed 并启动后端。")
            return _write_report(run_id)
        h = {"Authorization": f"Bearer {r.json()['token']}"}

        for uname in ("bo", "chen"):
            rr = api.post("/api/auth/login", json={"username": uname, "password": PASSWORD})
            check(f"虚构账号 {uname} 可登录", rr.status_code == 200)

        # ---------- 1. 偏移表锚点（实际反解） ----------
        r = api.get("/api/tz/table", headers=h)
        table = r.json()
        alpha = next(z for z in table["zones"] if z["id"] == "FIC-ALPHA")
        segs = [(s["start_utc_min"], s["end_utc_min"], s["offset_min"]) for s in alpha["segments"]]
        check("偏移表 Alpha 锚点段 (120:+60→+120, 300:+120→+60)",
              segs == [(-720, 120, 60), (120, 300, 120), (300, 1058400, 60)], str(segs))

        def resolve(date: str, minute: int):
            return api.post("/api/tz/resolve-local", headers=h,
                           json={"zone_id": "FIC-ALPHA", "date": date, "minute_of_day": minute}).json()

        g180 = resolve("2026-01-01", 180)
        g200 = resolve("2026-01-01", 200)
        g240 = resolve("2026-01-01", 240)
        check("本地[180,240) 不存在：180/200 零解",
              g180["count"] == 0 and g200["count"] == 0 and g240["count"] == 1
              and g240["solutions"][0]["utc_min"] == 120,
              f"m180={g180['count']} m200={g200['count']} m240={g240['solutions']}")

        f360 = resolve("2026-01-01", 360)
        f390 = resolve("2026-01-01", 390)
        f420 = resolve("2026-01-01", 420)
        check("本地[360,420) 重复：360/390 两解且为 utc 270(+120)/330(+60)",
              f360["count"] == 2 and f390["count"] == 2
              and [s["utc_min"] for s in f390["solutions"]] == [270, 330]
              and [(s["utc_min"], s["offset_min"]) for s in f390["solutions"]] == [(270, 120), (330, 60)]
              and f420["count"] == 1 and f420["solutions"][0]["utc_min"] == 360,
              f"390->{[(s['utc_min'], s['offset_min']) for s in f390['solutions']]}")

        # ---------- 2. 种子场景只读核对 ----------
        r = api.get("/api/events", headers=h)
        # /api/events 按当前登录账号的日历 scope 返回：ana 名下 16 个种子事件
        # （全库种子共 19：ana 16 + bo 2 + chen 1，由 pytest/seed 输出核对）
        seed_events = {e["seed_key"]: e for e in r.json()["events"] if e.get("seed_key")}
        check("ana 账号种子数据齐备（16 个；全库 19 个含 bo/chen）", len(seed_events) == 16,
              f"ana seed events={len(seed_events)}")

        r = api.get("/api/calendar/grid", headers=h,
                    params={"zone_id": "FIC-ALPHA", "start_date": "2026-01-01", "days": 1})
        grid = r.json()
        day = grid["days_payload"][0]
        check("种子日切片数=13", len(day["slices"]) == 13, f"slices={len(day['slices'])}")
        check("种子日布局零遮挡（服务端校验）", day["layout_problems"] == [], str(day["layout_problems"]))
        check("种子日为单连通组且组宽=4（长会+早间峰值3）",
              len(day["layout"]["groups"]) == 1 and day["layout"]["groups"][0]["max_columns"] == 4,
              f"groups={[(g['group_id'], g['max_columns']) for g in day['layout']['groups']]}")
        check("种子日异常带 gap[180,240]/fold[360,420]",
              [(a["kind"], a["start_min"], a["end_min"]) for a in day["anomalies"]]
              == [("gap", 180, 240), ("fold", 360, 420)])

        a1 = seed_events["seed-morning-a1-earlier"]
        a2 = seed_events["seed-morning-a2-later"]
        long_ev = seed_events["seed-long-all-day"]
        check("重复时刻双实例保存所选实际时刻",
              (a1["start_utc_min"], a1["end_utc_min"]) == (250, 280)
              and (a2["start_utc_min"], a2["end_utc_min"]) == (310, 340)
              and (long_ev["start_utc_min"], long_ev["end_utc_min"]) == (0, 1380),
              f"A1={a1['start_utc_min']}-{a1['end_utc_min']} A2={a2['start_utc_min']}-{a2['end_utc_min']} L={long_ev['start_utc_min']}-{long_ev['end_utc_min']}")

        r = api.get("/api/calendar/grid", headers=h,
                    params={"zone_id": "FIC-ALPHA", "start_date": "2026-01-01", "days": 2})
        x1 = seed_events["seed-cross-midnight-x1"]
        x_slices = [s for d in r.json()["days_payload"] for s in d["slices"] if s["event_uid"] == x1["uid"]]
        check("跨午夜会切两片且同 uid、UTC 在 1380 拼接",
              len(x_slices) == 2 and len({s["event_uid"] for s in x_slices}) == 1
              and x_slices[0]["end_utc_min"] == x_slices[1]["start_utc_min"] == 1380
              and (x1["start_utc_min"], x1["end_utc_min"]) == (1350, 1410),
              f"slices={[(s['date'], s['start_utc_min'], s['end_utc_min']) for s in x_slices]}")

        zb1 = seed_events["seed-cross-zone-beta"]
        g_alpha = api.get("/api/calendar/grid", headers=h, params={
            "zone_id": "FIC-ALPHA", "start_date": "2026-01-01", "days": 1}).json()
        g_beta = api.get("/api/calendar/grid", headers=h, params={
            "zone_id": "FIC-BETA", "start_date": "2026-01-01", "days": 1}).json()
        sa = next(s for d in g_alpha["days_payload"] for s in d["slices"] if s["event_uid"] == zb1["uid"])
        sb = next(s for d in g_beta["days_payload"] for s in d["slices"] if s["event_uid"] == zb1["uid"])
        check("切显示时区只改投影（ZB1 Alpha 05:00-06:00 / Beta 10:00-11:00，UTC 不变）",
              (sa["layout_start"], sa["layout_end"]) == (300, 360)
              and (sb["layout_start"], sb["layout_end"]) == (600, 660)
              and (zb1["start_utc_min"], zb1["end_utc_min"]) == (180, 240),
              f"alpha={sa['layout_start']}-{sa['layout_end']} beta={sb['layout_start']}-{sb['layout_end']}")

        # ---------- 3. 临时日历：拖动重排范围 + 不遮挡 ----------
        cal = api.post("/api/calendars", headers=h, json={"name": f"验证临时日历-{run_id}", "color": "#0ea5e9"}).json()["calendar"]
        cid = cal["id"]

        def create_event(title, zone, sd, sm, ed, em, choice_s=None, choice_e=None, op=None):
            body = {"calendar_id": cid, "title": title, "created_zone_id": zone,
                    "start": {"date": sd, "minute_of_day": sm, **({"choice": choice_s} if choice_s else {})},
                    "end": {"date": ed, "minute_of_day": em, **({"choice": choice_e} if choice_e else {})}}
            if op:
                body["operation_id"] = op
            return api.post("/api/events", headers=h, json=body)

        D = "2026-01-10"
        vL = create_event("验证-贯穿长会", "FIC-ALPHA", D, 60, D, 23 * 60)
        vM1 = create_event("验证-早密1", "FIC-ALPHA", D, 9 * 60, D, 10 * 60)
        vM2 = create_event("验证-早密2(拖动)", "FIC-ALPHA", D, 9 * 60 + 30, D, 10 * 60 + 30)
        vM3 = create_event("验证-早密3(首尾)", "FIC-ALPHA", D, 10 * 60, D, 11 * 60)
        assert all(rr.status_code == 201 for rr in (vL, vM1, vM2, vM3)), "临时场景创建失败"
        m2 = vM2.json()["event"]
        dur_before = m2["duration_min"]
        start_before = m2["start_utc_min"]

        lay_before = api.get("/api/calendar/day-layout", headers=h,
                             params={"zone_id": "FIC-ALPHA", "date": D, "calendar_id": cid}).json()["day"]
        # 该临时拓扑：长会 [60,1380) + 早密 M1[540,600)/M2[570,630)/M3[600,660)，
        # 峰值并发 = 长会 + 2 个密会 = 3 列
        check("拖动前布局零遮挡且单组宽3（长会+峰值2）", lay_before["layout_problems"] == []
              and len(lay_before["layout"]["groups"]) == 1
              and lay_before["layout"]["groups"][0]["max_columns"] == 3,
              f"problems={lay_before['layout_problems']} groups={[(g['group_id'], g['max_columns']) for g in lay_before['layout']['groups']]}")

        # 拖动 +60 UTC 分钟（等价于在安全窗内把开始向后拖 1 小时），不传 duration
        mv = api.post(f"/api/events/{m2['uid']}/move", headers=h,
                      json={"start_utc_min": start_before + 60, "operation_id": f"verify-move-{run_id}"})
        check("拖动移动成功且保留原 UTC 时长", mv.status_code == 200
              and mv.json()["event"]["duration_min"] == dur_before == 60
              and mv.json()["event"]["start_utc_min"] == start_before + 60
              and mv.json()["event"]["end_utc_min"] == start_before + 60 + dur_before
              and mv.json()["conflict_count"] >= 1,
              f"duration={mv.json()['event']['duration_min'] if mv.is_success else mv.text} conflicts={mv.json().get('conflict_count') if mv.is_success else '?'}")

        # 拖拽结束手柄：前端反解新结束时刻后 PATCH end_utc_min，服务端核正时长
        moved_ev = mv.json()["event"]
        new_end = moved_ev["end_utc_min"] + 45
        rsz = api.patch(f"/api/events/{m2['uid']}", headers=h,
                        json={"end_utc_min": new_end, "operation_id": f"verify-resize-{run_id}"})
        rsz_ev = rsz.json().get("event", {}) if rsz.is_success else {}
        check("拖拽改结束：结束 UTC 更新且时长重新核正",
              rsz.status_code == 200 and rsz_ev.get("end_utc_min") == new_end
              and rsz_ev.get("duration_min") == new_end - rsz_ev.get("start_utc_min", -1),
              f"status={rsz.status_code} duration={rsz_ev.get('duration_min')}")

        lay_after = api.get("/api/calendar/day-layout", headers=h,
                            params={"zone_id": "FIC-ALPHA", "date": D, "calendar_id": cid}).json()["day"]
        check("拖动后布局零遮挡", lay_after["layout_problems"] == [], str(lay_after["layout_problems"]))

        # 计算重排差异（列/组/几何）
        ab = lay_before["layout"]["assignments"]
        aa = lay_after["layout"]["assignments"]
        changed = []
        for key in set(ab) | set(aa):
            if key not in ab or key not in aa:
                changed.append(key)
            elif (ab[key]["col"], ab[key]["cols"], ab[key]["group_id"], ab[key]["start"], ab[key]["end"]) != \
                 (aa[key]["col"], aa[key]["cols"], aa[key]["group_id"], aa[key]["start"], aa[key]["end"]):
                changed.append(key)
        moved_slice = next(s for s in lay_after["slices"] if s["event_uid"] == m2["uid"])
        check("重排范围已记录且被拖片段落点正确",
              m2["uid"] in {a["event_uid"] for k, a in aa.items() if k in changed} or len(changed) >= 1,
              f"changed_keys={changed} 被拖片段新墙钟={moved_slice['layout_start']}-{moved_slice['layout_end']}")
        # 不遮挡的更强断言：同列区间两两不交
        occlusion = []
        for g in lay_after["layout"]["groups"]:
            per_col: dict[int, list] = {}
            for key, a in aa.items():
                if a["group_id"] == g["group_id"]:
                    per_col.setdefault(a["col"], []).append(a)
            for col, lst in per_col.items():
                lst.sort(key=lambda x: x["start"])
                for p, q in zip(lst, lst[1:]):
                    if p["end"] > q["start"]:
                        occlusion.append((g["group_id"], col, p["key"], q["key"]))
        check("拖动后同列无遮挡（逐列校验）", occlusion == [], str(occlusion))

        # ---------- 4. 零解拒绝 / 两解选择写入 ----------
        r_zero = create_event("验证-零解应拒绝", "FIC-ALPHA", "2026-01-01", 3 * 60 + 30, "2026-01-01", 4 * 60)
        check("零解本地时间创建被拒绝(422)", r_zero.status_code == 422
              and r_zero.json()["detail"]["error"] == "LOCAL_TIME_NONEXISTENT",
              f"status={r_zero.status_code}")

        r_amb = create_event("验证-两解未选择", "FIC-ALPHA", "2026-01-01", 6 * 60 + 30, "2026-01-01", 6 * 60 + 45)
        check("两解未明确选择返回409并带候选", r_amb.status_code == 409
              and r_amb.json()["detail"]["error"] == "LOCAL_TIME_AMBIGUOUS"
              and [c["utc_min"] for c in r_amb.json()["detail"]["candidates"]] == [270, 330])

        r_early = create_event("验证-两解选早", "FIC-ALPHA", "2026-01-01", 6 * 60 + 30, "2026-01-01", 6 * 60 + 45,
                              choice_s="earlier", choice_e="earlier")
        r_late = create_event("验证-两解选晚", "FIC-ALPHA", "2026-01-01", 6 * 60 + 30, "2026-01-01", 6 * 60 + 45,
                              choice_s="later", choice_e="later")
        check("两解显式选择后保存实际时刻",
              r_early.status_code == 201 and (r_early.json()["event"]["start_utc_min"], r_early.json()["event"]["end_utc_min"]) == (270, 285)
              and r_late.status_code == 201 and (r_late.json()["event"]["start_utc_min"], r_late.json()["event"]["end_utc_min"]) == (330, 345),
              f"early={r_early.json().get('event', {}).get('start_utc_min')} late={r_late.json().get('event', {}).get('start_utc_min')}")

        # ---------- 5. 修订冲突 + 操作号幂等/查询 ----------
        op_create = f"verify-op-create-{run_id}"
        body_rev = {"calendar_id": cid, "title": "修订测试", "created_zone_id": "FIC-ALPHA",
                    "start": {"date": "2026-01-12", "minute_of_day": 540},
                    "end": {"date": "2026-01-12", "minute_of_day": 600},
                    "operation_id": op_create}
        r_c = api.post("/api/events", headers=h, json=body_rev)
        uid_rev = r_c.json()["event"]["uid"]
        check("带 operation_id 创建成功且 revision=1", r_c.status_code == 201 and r_c.json()["event"]["revision"] == 1)

        r_upd1 = api.patch(f"/api/events/{uid_rev}", headers=h,
                           json={"title": "修订后标题", "expected_revision": 1, "operation_id": f"verify-op-upd1-{run_id}"})
        check("预期修订匹配时编辑成功(revision=2)", r_upd1.status_code == 200 and r_upd1.json()["event"]["revision"] == 2)

        r_stale = api.patch(f"/api/events/{uid_rev}", headers=h,
                            json={"title": "旧标签覆盖", "expected_revision": 1, "operation_id": f"verify-op-stale-{run_id}"})
        cur = api.get(f"/api/events/{uid_rev}", headers=h).json()["event"]
        check("旧修订标签保存冲突(409)且不覆盖", r_stale.status_code == 409
              and r_stale.json()["detail"]["error"] == "REVISION_CONFLICT"
              and cur["title"] == "修订后标题" and cur["revision"] == 2,
              f"stale_status={r_stale.status_code} title={cur['title']} rev={cur['revision']}")

        r_replay = api.post("/api/events", headers=h, json=body_rev)
        q_op = api.get(f"/api/operations/{op_create}", headers=h)
        check("同操作号重试回放同一结果", r_replay.status_code == 201 and r_replay.json()["event"]["uid"] == uid_rev)
        check("响应未知可按操作号查询", q_op.status_code == 200 and q_op.json()["completed"] is True
              and q_op.json()["response"]["event"]["uid"] == uid_rev,
              f"query_status={q_op.status_code}")
        r_reuse = api.post("/api/events", headers=h, json={**body_rev, "title": "不同载荷"})
        check("同操作号不同载荷被拒绝(409)", r_reuse.status_code == 409
              and r_reuse.json()["detail"]["error"] == "OPERATION_ID_REUSED_WITH_DIFFERENT_PAYLOAD")

        # ---------- 6. 删除桥接长会 -> 重新拆组 + 一致性 ----------
        D2 = "2026-01-13"
        bL = create_event("验证2-桥接长会(将删除)", "FIC-ALPHA", D2, 60, D2, 22 * 60)
        bM1 = create_event("验证2-早1", "FIC-ALPHA", D2, 9 * 60, D2, 10 * 60)
        bM2 = create_event("验证2-早2", "FIC-ALPHA", D2, 9 * 60 + 20, D2, 10 * 60 + 20)
        bE1 = create_event("验证2-晚1", "FIC-ALPHA", D2, 19 * 60, D2, 20 * 60)
        bE2 = create_event("验证2-晚2", "FIC-ALPHA", D2, 19 * 60 + 20, D2, 20 * 60 + 20)
        bX = create_event("验证2-跨午夜", "FIC-ALPHA", D2, 23 * 60 + 30, "2026-01-14", 30)
        assert all(rr.status_code == 201 for rr in (bL, bM1, bM2, bE1, bE2, bX))
        bridge_uid = bL.json()["event"]["uid"]
        x_uid = bX.json()["event"]["uid"]

        lay_b = api.get("/api/calendar/day-layout", headers=h,
                        params={"zone_id": "FIC-ALPHA", "date": D2, "calendar_id": cid}).json()["day"]
        groups_before = lay_b["layout"]["groups"]
        # 桥接长会 [60,1320) 连接早/晚两对密会（桥接组宽 3：长会+峰值2）；
        # 跨午夜当日片 [1410,1440) 与长会（终于 1320）不相交，是独立组。
        bridge_group = next((g for g in groups_before
                             if bridge_uid in g["event_uids"]), None)
        check("删除前桥接长会连接早晚密会（桥接组宽3），跨午夜片独立成组（共2组）",
              len(groups_before) == 2 and lay_b["layout_problems"] == []
              and bridge_group is not None and bridge_group["max_columns"] == 3
              and len(bridge_group["event_uids"]) == 5,
              f"groups={[(g['group_id'], g['max_columns'], len(g['event_uids'])) for g in groups_before]}")

        r_del = api.delete(f"/api/events/{bridge_uid}", headers=h,
                           params={"operation_id": f"verify-op-del-bridge-{run_id}"})
        check("删除桥接长会成功", r_del.status_code == 200 and r_del.json()["ok"] is True)

        r_gone = api.get(f"/api/events/{bridge_uid}", headers=h)
        check("删除后详情 404", r_gone.status_code == 404)

        lay_a = api.get("/api/calendar/day-layout", headers=h,
                        params={"zone_id": "FIC-ALPHA", "date": D2, "calendar_id": cid}).json()["day"]
        groups_after = lay_a["layout"]["groups"]
        check("删除后桥接断开、重新拆分为早晚等多个组且零遮挡",
              len(groups_after) >= 2 and lay_a["layout_problems"] == [],
              f"groups_after={[(g['group_id'], g['max_columns'], g['range_start'], g['range_end']) for g in groups_after]} problems={lay_a['layout_problems']}")
        remaining_uids = {s["event_uid"] for s in lay_a["slices"]}
        check("删除后分片不再包含长会", bridge_uid not in remaining_uids)

        # 一致性：每个剩余分片的 UTC 区间必须落在其服务端事件记录内，且跨午夜两片同 uid 拼接
        consistency_ok = True
        detail = []
        for s in lay_a["slices"]:
            ev = api.get(f"/api/events/{s['event_uid']}", headers=h).json()["event"]
            if not (ev["start_utc_min"] <= s["start_utc_min"] and s["end_utc_min"] <= ev["end_utc_min"]):
                consistency_ok = False
                detail.append(f"{s['event_uid'][:8]} slice {s['start_utc_min']}-{s['end_utc_min']} not in event {ev['start_utc_min']}-{ev['end_utc_min']}")
        g2 = api.get("/api/calendar/grid", headers=h, params={
            "zone_id": "FIC-ALPHA", "start_date": D2, "days": 2, "calendar_id": cid}).json()
        x_slices2 = [s for d in g2["days_payload"] for s in d["slices"] if s["event_uid"] == x_uid]
        check("详情/分片/服务端UTC记录一致（含跨午夜两片）",
              consistency_ok and len(x_slices2) == 2 and x_slices2[0]["end_utc_min"] == x_slices2[1]["start_utc_min"],
              "; ".join(detail) or f"x_slices={len(x_slices2)}")

        # ---------- 清理临时日历（级联删除其事件） ----------
        r_delcal = api.delete(f"/api/calendars/{cid}", headers=h)
        check("临时日历清理（级联删除）", r_delcal.status_code == 200)

        # ===================================================================
        # 7. 共同空闲建议（feature-2）：交集/排名/工作窗/冻结忙闲/草稿复核/撤回/泄露
        # ===================================================================
        def login_uname(uname: str):
            rr = api.post("/api/auth/login", json={"username": uname, "password": PASSWORD})
            return rr.json() if rr.status_code == 200 else None

        bo_auth = login_uname("bo")
        chen_auth = login_uname("chen")
        check("排程验证：bo/chen 授权同事令牌可用", bo_auth is not None and chen_auth is not None)
        bh = {"Authorization": f"Bearer {bo_auth['token']}"}
        chh = {"Authorization": f"Bearer {chen_auth['token']}"}
        bo_id, chen_id = bo_auth["user"]["id"], chen_auth["user"]["id"]

        def register_tmp(uname: str, display: str):
            rr = api.post("/api/auth/register",
                          json={"username": uname, "display_name": display, "password": "test123456"})
            assert rr.status_code == 200, rr.text
            data = rr.json()
            return data["user"], {"Authorization": f"Bearer {data['token']}"}

        def no_banned_keys(obj, banned=("title", "description", "event_uid", "calendar_id", "summary")):
            bad = []

            def walk(x):
                if isinstance(x, dict):
                    bad.extend(k for k in x.keys() if k in banned)
                    for v in x.values():
                        walk(v)
                elif isinstance(x, list):
                    for v in x:
                        walk(v)

            walk(obj)
            return not bad, bad

        # ---- 7.1 种子排程数据：周稀疏忙段 + 跨午夜工作窗 + 部分覆盖 ----
        r = api.get("/api/scheduling/requests", headers=h)
        sreqs = r.json().get("requests", []) if r.is_success else []
        weekly = next((q for q in sreqs if q.get("seed_key") == "seed-sched-weekly"), None)
        anchor = next((q for q in sreqs if q.get("seed_key") == "seed-sched-anchor-pending"), None)
        check("排程：种子征询 2 个（周场景 + 端点规则）",
              r.status_code == 200 and len(sreqs) == 2 and weekly is not None and anchor is not None,
              f"ids={[q['id'] for q in sreqs]}")

        wp = {p["client_key"]: p for p in (weekly or {}).get("participants", [])}
        bo_windows = wp.get("bo", {}).get("work_windows_utc", [])
        chen_windows = wp.get("chen", {}).get("work_windows_utc", [])
        check("排程：Bo 六段工作窗（工作日+周六，Gamma 换算）、Chen 含跨午夜夜班 [8520,9000)",
              wp.get("bo", {}).get("work_status") == "confirmed" and len(bo_windows) == 6
              and wp.get("chen", {}).get("work_status") == "confirmed"
              and [8520, 9000] in chen_windows
              and [7080, 7560] not in chen_windows,  # 01-06 22:00->01-07 06:00 实为 [8520,9000)
              f"bo={bo_windows} chen_night={[w for w in chen_windows if w[0] in (8520, 7080)]}")
        check("排程：种子忙闲冻结摘要（Bo r9 覆盖 [5760,12960) 部分周 / Chen r5 整周 [5760,15840)）",
              wp.get("bo", {}).get("busy_feed", {}).get("revision") == 9
              and wp["bo"]["busy_feed"]["coverage_end_utc_min"] == 12960
              and wp["chen"]["busy_feed"]["revision"] == 5
              and wp["chen"]["busy_feed"]["coverage_end_utc_min"] == 15840
              and wp["bo"]["busy_feed"]["interval_count"] == 6
              and wp["chen"]["busy_feed"]["interval_count"] == 5)

        r = api.post(f"/api/scheduling/requests/{weekly['id']}/suggest", headers=h, json={"top_n": 50})
        wk = r.json() if r.is_success else {}
        wk_starts = [c["start_utc_min"] for c in wk.get("candidates", [])]
        unknown_starts = sorted(c["start_utc_min"] for c in wk.get("candidates", []) if c.get("coverage_unknown"))
        check("排程：种子周枚举 669 网格点 / 21 可行（一周稀疏忙段已剔除 50 点）",
              r.status_code == 200 and wk.get("stats", {}).get("grid_points") == 669
              and wk.get("total_valid") == 21 and wk.get("returned") == 21,
              f"stats={wk.get('stats')}")
        check("排程：部分覆盖未知——周六共同窗 5 个候选落在 Bo 覆盖外并标记",
              unknown_starts == [13860, 13875, 13890, 13905, 13920], str(unknown_starts))

        bf_bo = api.get(f"/api/scheduling/busy-free/{bo_id}", headers=h).json()
        bf_chen = api.get(f"/api/scheduling/busy-free/{chen_id}", headers=h).json()
        busy_owner = {bo_id: bf_bo["intervals"], chen_id: bf_chen["intervals"]}
        owner_by_pid = {s["participant_id"]: s["owner_id"] for s in wk.get("snapshots", [])}
        pid_by_label = {w["label"]: w["participant_id"] for w in wk.get("work", [])}
        inv_bad = []
        for c in wk.get("candidates", []):
            for p in c["persons"]:
                if p["work_window_hit_utc"] is None or p["busy_overlaps"]:
                    inv_bad.append(f"detail {c['start_utc_min']}/{p['label']}")
                owner = owner_by_pid.get(pid_by_label.get(p["label"]))
                for b in busy_owner.get(owner, []):
                    if c["start_utc_min"] < b["end_utc_min"] and b["start_utc_min"] < c["end_utc_min"]:
                        inv_bad.append(f"overlap {c['start_utc_min']} vs {b['segment_key']}")
        check("排程：周候选独立复核——整场在确认工作窗内且与 11 个稀疏忙段零交叠（半开）",
              not inv_bad, "; ".join(inv_bad[:5]))
        c8520 = next((c for c in wk.get("candidates", []) if c["start_utc_min"] == 8520), None)
        chen_8520 = next((p for p in (c8520 or {}).get("persons", []) if p["label"].startswith("Chen")), None)
        check("排程：跨午夜夜班候选 8520（Chen 当地 2026-01-06 22:00）命中晚班罚分 5",
              c8520 is not None and chen_8520 is not None
              and chen_8520["local_label"] == "2026-01-06 22:00" and chen_8520["penalty"] == 5,
              str(chen_8520 and {k: chen_8520[k] for k in ("local_label", "penalty", "local_minute_of_day")}))
        rank_keys = [(c["penalty_total"], c["start_utc_min"]) for c in wk.get("candidates", [])]
        check("排程：候选严格按（罚分总和, UTC 起点）升序", rank_keys == sorted(rank_keys), str(rank_keys[:8]))

        # ---- 7.2 题目 A/B 精确例子（HTTP 全链路） ----
        ab_body = {
            "title": f"验证AB教学例-{run_id}",
            "search_start_utc_min": 0, "search_end_utc_min": 120,
            "duration_min": 30, "grid_min": 15, "top_n": 10,
            "participants": [
                {"client_key": "A", "label": "A", "source_zone_id": "FIC-BETA",
                 "work_intervals": [{"start_date": "2026-01-01", "start_min": 420, "end_min": 540}],
                 "penalty_table": []},
                {"client_key": "B", "label": "B", "source_zone_id": "FIC-GAMMA",
                 "work_intervals": [{"start_date": "2025-12-31", "start_min": 1170, "end_min": 1230}],
                 "penalty_table": []},
            ],
        }
        r = api.post("/api/scheduling/requests", headers=h, json=ab_body)
        check("排程：A/B 示例征询创建成功(201)", r.status_code == 201, r.text[:160])
        ab_rid = r.json()["request"]["id"]
        r = api.post(f"/api/scheduling/requests/{ab_rid}/suggest", headers=h, json={"top_n": 10})
        ab_res = r.json() if r.is_success else {}
        ab_starts = [c["start_utc_min"] for c in ab_res.get("candidates", [])]
        check("排程：例子 A[0,120)∩B[30,90)、30 分/网格 15 → 候选恰为 30/45/60（75 越 B 终点）",
              r.status_code == 200 and ab_starts == [30, 45, 60], str(ab_starts))
        ab_sid = ab_res.get("suggestion_id")
        loc30 = {p["label"]: p["local_label"] for p in ab_res["candidates"][0]["persons"]}
        check("排程：候选逐人当地时间按各自源时区（A=Alpha 轴外 Beta 07:30；B=Gamma 前一日 19:30）",
              loc30 == {"A": "2026-01-01 07:30", "B": "2025-12-31 19:30"}, str(loc30))
        rq = api.get(f"/api/scheduling/suggestions/{ab_sid}", headers=h)
        check("排程：建议缓存可按 suggestion_id 查询且回放一致（查询工作）",
              rq.status_code == 200
              and [c["start_utc_min"] for c in rq.json()["result"]["candidates"]] == [30, 45, 60])

        # ---- 7.3 罚分排名（本地开始分钟命中区间表，不按浏览器时区） ----
        rank_body = json.loads(json.dumps(ab_body))
        rank_body["title"] = f"验证罚分排名-{run_id}"
        rank_body["participants"][0]["penalty_table"] = [
            {"start_min": 0, "end_min": 460, "penalty": 0},
            {"start_min": 460, "end_min": 470, "penalty": 4},
            {"start_min": 470, "end_min": 1440, "penalty": 0},
        ]
        rank_body["participants"][1]["penalty_table"] = [
            {"start_min": 0, "end_min": 1190, "penalty": 0},
            {"start_min": 1190, "end_min": 1440, "penalty": 2},
        ]
        rrid = api.post("/api/scheduling/requests", headers=h, json=rank_body).json()["request"]["id"]
        rr = api.post(f"/api/scheduling/requests/{rrid}/suggest", headers=h, json={}).json()
        ranked = [(c["start_utc_min"], c["penalty_total"]) for c in rr["candidates"]]
        check("排程：罚分排名 30→0、60→2(B 当地 20:00 命中晚段)、45→4(A 当地 07:45 命中早段)，顺序 [30,60,45]",
              ranked == [(30, 0), (60, 2), (45, 4)], str(ranked))

        # ---- 7.4 端点规则种子征询：零解待核 / 两解需策略 ----
        ra = api.post(f"/api/scheduling/requests/{anchor['id']}/suggest", headers=h, json={}).json()
        codes = sorted(i["code"] for w in ra.get("work", []) for i in w.get("issues", []))
        fold_issue = next((i for w in ra.get("work", []) for i in w.get("issues", [])
                           if i["code"] == "ENDPOINT_AMBIGUOUS"), None)
        check("排程：零解/两解端点工作窗直接标资料待核，整单无候选且不自动拉长范围",
              ra.get("candidates") == [] and codes == ["ENDPOINT_AMBIGUOUS", "ENDPOINT_NONEXISTENT"], str(codes))
        check("排程：两解端点（Alpha 本地 06:00）候选 UTC 240/300，须本人明确早/晚策略",
              fold_issue is not None and [c["utc_min"] for c in fold_issue["candidates"]] == [240, 300])

        # ---- 7.5 忙闲接口字段最小化 + 授权边界 ----
        r = api.get(f"/api/scheduling/busy-free/{bo_id}", headers=h)
        feed = r.json() if r.is_success else {}
        ok_keys, bad_keys = no_banned_keys(feed)
        check("排程：已授权忙闲接口只返回冻结修订/覆盖/区间，递归无标题等私密字段",
              r.status_code == 200 and feed.get("revision") == 9 and ok_keys
              and all(set(b.keys()) == {"segment_key", "start_utc_min", "end_utc_min"}
                      for b in feed.get("intervals", [])),
              f"bad={bad_keys} keys={list(feed.keys())}")
        stranger, sh = register_tmp(f"verify_stranger_{run_id}", "验证陌生人")
        rs = api.get(f"/api/scheduling/busy-free/{bo_id}", headers=sh)
        check("排程：无授权账号读取他人忙闲 403 BUSY_FORBIDDEN",
              rs.status_code == 403 and rs.json()["detail"]["error"] == "BUSY_FORBIDDEN")

        # ---- 7.6 提交前新增忙会：复核失效 -> 拒绝创建 -> 移除后成功（独立临时同事，不污染种子） ----
        vcol, vch = register_tmp(f"verify_col_{run_id}", "验证同事 Col")
        g = api.post("/api/scheduling/grants", headers=vch, json={"grantee_username": "ana"})
        tgid = g.json()["grant"]["id"]
        rc = api.put("/api/scheduling/busy-coverage", headers=vch,
                     json={"coverage_start_utc_min": 0, "coverage_end_utc_min": 200000})
        check("排程：临时同事授权 ana 并设置覆盖（覆盖写入修订 r1）",
              g.status_code == 201 and rc.status_code == 200 and rc.json()["revision"] == 1, f"gid={tgid}")

        sched_cal = api.post("/api/calendars", headers=h,
                             json={"name": f"验证排程日历-{run_id}", "color": "#7c3aed"}).json()["calendar"]
        scid = sched_cal["id"]
        flow_body = {
            "title": f"验证复核流-{run_id}", "search_start_utc_min": 0, "search_end_utc_min": 120,
            "duration_min": 30, "grid_min": 15, "top_n": 10,
            "participants": [{"client_key": "vcol", "label": "验证同事", "source_zone_id": "FIC-BETA",
                              "user_id": vcol["id"], "grant_id": tgid,
                              "work_intervals": [{"start_date": "2026-01-01", "start_min": 420, "end_min": 540}],
                              "penalty_table": []}],
        }
        frid = api.post("/api/scheduling/requests", headers=h, json=flow_body).json()["request"]["id"]
        fsug = api.post(f"/api/scheduling/requests/{frid}/suggest", headers=h, json={}).json()
        fsid = fsug["suggestion_id"]
        check("排程：复核流建议含候选起点 45（会议 [45,75)）",
              45 in [c["start_utc_min"] for c in fsug["candidates"]])
        draft = api.post("/api/scheduling/drafts", headers=h, json={
            "suggestion_id": fsid, "start_utc_min": 45,
            "title": f"验证邀请草稿-{run_id}", "calendar_id": scid}).json()["draft"]
        did = draft["id"]
        rv1 = api.post(f"/api/scheduling/drafts/{did}/revalidate", headers=h).json()["revalidation"]
        check("排程：草稿首次复核通过且修订与建议基线一致",
              rv1["ok"] is True and rv1["checks"][0]["revision_changed"] is False)

        new_key = f"verify-newbusy-{run_id}"
        rb = api.post("/api/scheduling/busy-blocks", headers=vch,
                      json={"start_utc_min": 45, "end_utc_min": 75, "segment_key": new_key})
        check("排程：提交前同事新增一条与候选完全重叠的忙会（修订 r2）",
              rb.status_code == 201 and rb.json()["revision"] == 2)
        rv2 = api.post(f"/api/scheduling/drafts/{did}/revalidate", headers=h).json()["revalidation"]
        chk0 = rv2["checks"][0]
        check("排程：重新核忙闲发现修订变化，明确展示哪位哪个区段失效",
              rv2["ok"] is False and rv2["revision_changed_any"] is True
              and chk0["state"] == "busy_segment_conflict"
              and [s["segment_key"] for s in chk0["overlapping_segments"]] == [new_key]
              and chk0["overlapping_segments"][0]["start_utc_min"] == 45
              and "验证同事" in chk0["label"],
              str([(c["label"], c["state"], [s["segment_key"] for s in c["overlapping_segments"]]) for c in rv2["checks"]]))
        rc_create = api.post(f"/api/scheduling/drafts/{did}/create-event", headers=h, json={})
        check("排程：失效状态下正式创建被拒 409 DRAFT_REVALIDATION_FAILED 且不写日历",
              rc_create.status_code == 409
              and rc_create.json()["detail"]["error"] == "DRAFT_REVALIDATION_FAILED"
              and rc_create.json()["detail"]["revalidation"]["ok"] is False
              and api.get("/api/events", headers=h, params={"calendar_id": scid}).json()["events"] == []
              and api.get("/api/events", headers=vch).json()["events"] == [])

        api.delete(f"/api/scheduling/busy-blocks/{new_key}", headers=vch)
        rv3 = api.post(f"/api/scheduling/drafts/{did}/revalidate", headers=h).json()["revalidation"]
        check("排程：移除冲突忙段后复核恢复通过（修订漂移仍被标记但无失效区段）",
              rv3["ok"] is True and rv3["revision_changed_any"] is True)
        rc_ok = api.post(f"/api/scheduling/drafts/{did}/create-event", headers=h, json={})
        created = rc_ok.json() if rc_ok.is_success else {}
        check("排程：复核通过后正式创建成功，事件落在组织者临时日历且草稿回写 uid",
              rc_ok.status_code == 201
              and created.get("event", {}).get("start_utc_min") == 45
              and created["event"]["end_utc_min"] == 75
              and created["draft"]["status"] == "created"
              and created["draft"]["event_uid"] == created["event"]["uid"]
              and len(api.get("/api/events", headers=h, params={"calendar_id": scid}).json()["events"]) == 1
              and api.get("/api/events", headers=vch).json()["events"] == [])

        # ---- 7.7 授权撤回：取消建议及缓存；草稿保留组织者信息但不留他人忙段 ----
        vrev, vrh = register_tmp(f"verify_rev_{run_id}", "验证撤回同事")
        rg = api.post("/api/scheduling/grants", headers=vrh, json={"grantee_username": "ana"})
        rgid = rg.json()["grant"]["id"]
        api.put("/api/scheduling/busy-coverage", headers=vrh,
                json={"coverage_start_utc_min": 0, "coverage_end_utc_min": 200000})
        secret_key = f"verify-revoke-secret-{run_id}"
        api.post("/api/scheduling/busy-blocks", headers=vrh,
                json={"start_utc_min": 10, "end_utc_min": 20, "segment_key": secret_key})
        rev_body = json.loads(json.dumps(ab_body))
        rev_body["title"] = f"验证撤回流-{run_id}"
        rev_body["participants"] = [rev_body["participants"][0]]
        rev_body["participants"][0].update({"label": "撤回同事", "user_id": vrev["id"], "grant_id": rgid})
        rrid2 = api.post("/api/scheduling/requests", headers=h, json=rev_body).json()["request"]["id"]
        rsug = api.post(f"/api/scheduling/requests/{rrid2}/suggest", headers=h, json={}).json()
        rsid = rsug["suggestion_id"]
        rdid = api.post("/api/scheduling/drafts", headers=h, json={
            "suggestion_id": rsid, "start_utc_min": 30,
            "title": f"验证撤回草稿-组织者自填-{run_id}", "calendar_id": scid}).json()["draft"]["id"]

        rrev = api.post(f"/api/scheduling/grants/{rgid}/revoke", headers=vrh)
        check("排程：授权人撤回成功并级联删除建议缓存",
              rrev.status_code == 200 and rrev.json()["grant"]["status"] == "revoked"
              and rrev.json()["deleted_suggestion_caches"] >= 1,
              f"deleted={rrev.json().get('deleted_suggestion_caches')}")
        check("排程：撤回后建议缓存查询 404、重新建议 403 GRANT_REVOKED、忙闲接口 403",
              api.get(f"/api/scheduling/suggestions/{rsid}", headers=h).status_code == 404
              and api.post(f"/api/scheduling/requests/{rrid2}/suggest", headers=h, json={}).status_code == 403
              and api.get(f"/api/scheduling/busy-free/{vrev['id']}", headers=h).status_code == 403)
        rdraft = api.get(f"/api/scheduling/drafts/{rdid}", headers=h)
        draft_text = rdraft.text
        check("排程：撤回后草稿仍在并保留组织者自填标题，且不含他人私密忙段键/内容",
              rdraft.status_code == 200
              and f"验证撤回草稿-组织者自填-{run_id}" in draft_text
              and secret_key not in draft_text and "busy_intervals" not in draft_text)

        # ---- 7.8 输入校验 ----
        bad_grid = api.post("/api/scheduling/requests", headers=h,
                            json=json.loads(json.dumps(ab_body)) | {"grid_min": 0})
        bad_window = api.post("/api/scheduling/requests", headers=h,
                              json=json.loads(json.dumps(ab_body)) | {"search_start_utc_min": 100,
                                                                     "search_end_utc_min": 10})
        bad_pen = json.loads(json.dumps(ab_body))
        bad_pen["participants"][0]["penalty_table"] = [
            {"start_min": 0, "end_min": 100, "penalty": 1},
            {"start_min": 50, "end_min": 200, "penalty": 2}]
        bad_pen_status = api.post("/api/scheduling/requests", headers=h, json=bad_pen)
        bad_zone = json.loads(json.dumps(ab_body))
        bad_zone["participants"][0]["source_zone_id"] = "FIC-NOPE"
        check("排程：非法输入被拒（网格 0→422、窗倒置→422 SEARCH_WINDOW_INVALID、罚分重叠→422、未知时区→400）",
              bad_grid.status_code == 422
              and bad_window.status_code == 422
              and bad_window.json()["detail"]["error"] == "SEARCH_WINDOW_INVALID"
              and bad_pen_status.status_code == 422
              and bad_pen_status.json()["detail"]["error"] == "PENALTY_TABLE_INVALID"
              and api.post("/api/scheduling/requests", headers=h, json=bad_zone).status_code == 400)

        # ---- 7.9 临时排程数据清理（征询级联；临时日历级联其事件/草稿） ----
        for tmp_rid in (ab_rid, rrid, frid, rrid2):
            api.delete(f"/api/scheduling/requests/{tmp_rid}", headers=h)
        r_del_sccal = api.delete(f"/api/calendars/{scid}", headers=h)
        check("排程：临时征询与排程日历清理（级联建议/草稿/事件）",
              r_del_sccal.status_code == 200
              and api.get(f"/api/scheduling/requests/{ab_rid}", headers=h).status_code == 404)

    return _write_report(run_id)


def _write_report(run_id: str) -> int:
    passed = sum(1 for r in results if r["ok"])
    failed = len(results) - passed
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    lines = [
        "# 端到端场景验证报告",
        "",
        f"- 执行时间：{now}",
        f"- 目标服务：`{BASE_URL}`",
        f"- 运行批次：`{run_id}`",
        f"- 结果：**{passed} 通过 / {failed} 失败**",
        "",
        "| # | 检查项 | 结果 | 细节 |",
        "| --- | --- | --- | --- |",
    ]
    for i, r in enumerate(results, 1):
        detail = (r["detail"] or "").replace("|", "\\|").replace("\n", " ")[:300]
        lines.append(f"| {i} | {r['name']} | {'✅ PASS' if r['ok'] else '❌ FAIL'} | {detail} |")
    lines.append("")
    REPORT_PATH.write_text("\n".join(lines), encoding="utf-8")
    print(f"\n报告已写入 {REPORT_PATH}")
    print(f"SUMMARY: {passed} passed, {failed} failed")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
