# 虚构时区多时区日历（React + TypeScript + FastAPI + PostgreSQL）

跨地区团队安排会议的多时区日历应用。所有时区**完全依据随项目提供的虚构偏移表**
[`tz/offset_table.json`](tz/offset_table.json)，不读取/猜测浏览器时区；事件以
**UTC 整数分钟**与创建时区落库，区间左闭右开、终点严格晚于起点；显示时区切换
只改变投影。支持建日历、创建/拖拽单次会议、日/周视图、冲突提示、区间分栏布局、
零解拒绝与两解显式选择、乐观修订与 operation_id 幂等查询。账号为本地虚构账号，
不接真实邮箱。

**本批次新增「🤝 共同空闲建议」排程能力**（`/api/scheduling/*` + 前端「共同空闲」
视图）：每人提供源时区工作日期与本地工作区间（跨午夜拆相邻日期、按偏移表转 UTC；
零解端点工作窗标「资料待核」，两解端点必须本人明确早/晚策略、不自动拉长范围）；
读取**已授权**忙闲接口，该接口只返回冻结修订下的忙区间与覆盖范围、**不返回标题**，
覆盖之外未知；组织者给定有限 UTC 搜索窗、正整数时长与分钟网格，候选起点为搜索窗
起点的网格倍数，整场须落在所有人确认工作窗内且不交任何忙区间（端点相接允许）；
按「罚分总和 → UTC 起点」排序输出前若干候选与逐人当地时间，罚分由各人**源时区**
本地开始分钟命中罚分区间表；选候选只生成邀请草稿，正式创建前重新核忙闲修订，
变化即展示哪位哪个区段失效；授权撤回后取消建议与缓存，草稿仅保留组织者自填信息、
不留他人私密忙段。详见[第 8 节](#8-共同空闲建议feature-2模型与验收路径)。

---

## 1. 一键启动（Docker Compose，推荐验收方式）

要求：Docker / Docker Compose v2。

```bash
cd /workspace/133-feature-2   # 仓库根目录（含 docker-compose.yml）
docker compose up --build
```

启动后：

| 服务 | 地址 | 说明 |
| --- | --- | --- |
| 前端（nginx 静态站 + `/api` 反代） | http://localhost:8080 | 应用入口 |
| 后端 FastAPI | http://localhost:8000 | 健康检查 `/api/health` |
| OpenAPI / Swagger UI | http://localhost:8000/docs | 全栈项目亦自带可运行文档 |
| PostgreSQL 18 | 容器内网 `db:5432` | 数据卷 `ftc_pgdata`；默认**不发布**宿主 5432，避免与本机已有 PG 冲突 |

后端容器入口会等待数据库健康、自动执行**幂等种子**（演示账号 + 题目场景数据），
然后启动 uvicorn。停止：`docker compose down`（加 `-v` 会清空数据卷）。

> 构建源已配置国内镜像：pip 走清华源、npm 走 npmmirror、Maven 不涉及。

---

## 2. 测试账号（本地虚构账号，密码均为 `fictional123`）

| 账号 | 显示名 | 内容 |
| --- | --- | --- |
| `ana` | Ana（跨区组织者） | 2 个日历、16 个种子事件，含全部题目场景（早晚密会组、贯穿长会、重复时刻双实例、跨午夜、跨区对照、今日会议）；另拥有 2 个种子排程征询与对 bo/chen 的有效忙闲授权 |
| `bo` | Bo（成员） | 1 个日历、2 个 FIC-GAMMA 事件；忙闲源含 6 个一周稀疏忙段（冻结 r9，覆盖 2026-01-05~01-09）与对 ana 的授权 |
| `chen` | Chen（成员） | 1 个日历、1 个 FIC-DELTA 事件；忙闲源含 5 个稀疏忙段（r5，覆盖整周）与跨午夜工作窗 |

也可以在登录页切换到「注册本地账号」创建新账号（用户名仅字母数字 `_.\-`，
密码 ≥6 位；注册即自动获得「我的日历」）。验证脚本会用 `verify_col_<批次>` 等
一次性账号完成撤回/新增忙会流程，跑完即弃（仅留在隔离开发库，不影响种子）。

**验收推荐路径**：用 `ana / fictional123` 登录 → 点右上角
「🎯 跳转 2026-01-01 锚点场景」（自动切到日视图 + `FIC-ALPHA` + 展开布局诊断）：

- 时间轴上可见红色斜纹 **不存在时段 03:00–04:00（本地 [180,240)）** 与橙色斜纹
  **重复时段 06:00–07:00（本地 [360,420)）**；
- 06:10–06:40 有两张同钟面的块：`A1 …选「早一次」`（UTC 250–280，偏移 +120）
  与 `A2 …选「晚一次」`（UTC 310–340，偏移 +60），它们在钟面投影上同格、
  被分栏算法分到不同列，互不遮挡；
- 贯穿长会「【贯穿长会】跨地区全天对齐会」UTC [0,1380) 桥接全天，
  当日布局为**单个冲突连通组、组宽 4 列**；早间 6 场、晚间 4 场密会按
  `(起点, 终点, 事件号)` 排序逐项取最小可用列；
- 跨午夜交接会 X1（23:30–次日 00:30）在 01-01 与 01-02 各有一个切片，
  两片指向同一 `uid`，UTC 在第 1380 分钟无缝拼接；
- 拖动任意会议块上下移动：开始时刻改变、**UTC 持续分钟数保持**，
  底部诊断面板记录重排片段与范围；拖动块底边可改结束时间（重新反解并核正时长）；
  若拖拽落点落在 06:00–07:00 重复窗口，同样会弹出「早一次/晚一次」选择框，
  明确选择后才提交（不会静默替你选解）；
- 空白网格按住拖出时间段 → 弹窗；把时间改成 `03:30` 会报「零解不存在」且禁止保存；
  改成 `06:30` 会出现「早一次 / 晚一次」两张候选卡，必须明确选择；
- 编辑弹窗左下角有「删除会议」（带确认与预期修订），删除后该事件所有日切片消失、
  详情接口 404，可对照 `scripts/verify_scenarios.py` 的删桥接长会一致性检查。

**共同空闲验收路径**：登录 `ana / fictional123` → 顶栏切到「🤝 共同空闲」：

- 左侧列出两个种子征询：`【种子】下周跨区一小时共同空闲（2026-01-05 周）` 与
  `【种子】工作窗端点规则演示（零解待核 / 两解选策略）`；选中即自动计算。
- 周场景返回 21 个可行候选（15 分钟网格扫描 669 点）：排名前 8 中可见
  2026-01-07/01-08 的零罚分候选与**周六 5 个「覆盖外未知」候选**
  （UTC 13860–13920，Bo 的忙闲覆盖只到 12960）；每个候选展开逐人当地时间与
  罚分命中区间；Chen 在跨午夜夜班起点 UTC 8520（当地 2026-01-06 22:00）
  命中晚班罚分 5。
- 端点规则征询中三位「路标同事」分别展示 `ENDPOINT_NONEXISTENT`（03:30 零解）、
  `ENDPOINT_AMBIGUOUS`（06:00 两解 UTC 240/300，需选早/晚）与已明确选早的
  确认窗 `[240,540)`；整单候选为空并列出待核原因。
- 点候选「生成邀请草稿」→ 填标题/选日历 → 草稿出现在左下；点「重新核忙闲修订」
  可看逐人修订号与失效区段；点「正式创建邀请」服务端会再次实时复核。
  用 `bo / fictional123` 登录后在左侧「忙闲授权」可对种子授权点「撤回授权」，
  撤回后 ana 侧建议缓存消失、重算返回 403，草稿仍保留但不含忙段内容。
- 点「+ 新建排程征询」→「🎯 载入题目 A/B 示例」→ 创建并计算，候选起点
  **恰为 30 / 45 / 60**（开始 75 越 B 窗 [30,90) 终点）；把两人罚分表改成
  脚本 7.3 的档位可看到排名变为 `30(0) → 60(2) → 45(4)`。

---

## 3. 本地开发启动（本工作区已实际执行的方式）

容器内预装运行时：Python 3.12.10（`/opt/python-3.12/bin/python3`）、
Node 22.14 / npm 10.9.2（`/opt/node-22/bin/node`、`/opt/node-22/bin/npm`）、
PostgreSQL 18（`127.0.0.1:5432`，库/用户/密码均为 `ccdev`，库 `ccdev` 已存在；
测试库 `ccdev_test` 已创建）。本工作区已建好项目专用 `.venv` 与
`frontend/node_modules`，依赖均已安装。

### 3.1 后端（FastAPI + SQLAlchemy + PostgreSQL）

```bash
cd /workspace/133-feature-2/backend

# 首次：创建项目专用 venv 并安装依赖（仓库内已建好 .venv 且依赖已装，可跳过）
/opt/python-3.12/bin/python3 -m venv ../.venv
../.venv/bin/pip install -r requirements.txt   # 已配置清华源

# 初始化表结构并写入幂等种子（对 ccdev 库；含共同空闲种子数据）
../.venv/bin/python -m app.seed
# 如需重建演示账号数据：../.venv/bin/python -m app.seed --reset

# 启动 API（http://127.0.0.1:8000，文档 /docs）
../.venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

可用环境变量覆盖：`DATABASE_URL`（默认
`postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/ccdev`）、
`TZ_TABLE_PATH`（默认自动定位仓库根 `tz/offset_table.json`）、`CORS_ORIGINS`。

### 3.2 前端（React 18 + TypeScript + Vite）

```bash
cd /workspace/133-feature-2/frontend

# 安装依赖（node_modules 已安装；若 npm 缓存目录属主报错，改用可写缓存：
# npm_config_cache=/tmp/npm-cache /opt/node-22/bin/npm install）
/opt/node-22/bin/npm install

# 开发服务器 http://127.0.0.1:5173 ，/api 自动代理到 127.0.0.1:8000
/opt/node-22/bin/npm run dev

# 类型检查 + 生产构建（产物 frontend/dist）
/opt/node-22/bin/npm run build
```

生产形态也可用任意静态服务器托管 `frontend/dist`，并把 `/api` 反代到后端
（容器镜像已内置 nginx 配置 `frontend/nginx.conf`）。

---

## 4. 验证方式与实际执行结论

> 以下命令均在本容器内**实际运行过**，结论为真实输出；完整逐项报告见
> [`VERIFICATION_REPORT.md`](VERIFICATION_REPORT.md)（由脚本生成）。

### 4.1 后端自动化测试（44 项全部通过）

```bash
cd /workspace/133-feature-2/backend
DATABASE_URL=postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/ccdev_test \
  ../.venv/bin/python -m pytest tests/ -q
# 结果：44 passed（基线 29 + 共同空闲 15）
```

`tests/` 覆盖：偏移表两个锚点的精确反解（`[180,240)` 零解、
`[360,420)` 两解 UTC 270/330）、覆盖范围外不回退、跨午夜切片 UTC↔本地一致性、
布局排序/最小可用列/半开边界/组宽/删桥拆组/拖动重排、API 全流程
（注册登录、零解 422、两解 409+候选、修订冲突 409 不覆盖、operation_id
幂等回放与按号查询、拖动保时长、跨午夜两片、切时区投影不变、冲突不拒绝、
跨账号隔离）、种子场景与删除桥接长会一致性；以及 `test_scheduling.py` 的
题目 A/B 候选 `[30,45,60]`、罚分排名 `[30,60,45]`（按各人源时区本地分钟）、
半开端点相接、跨午夜夜班 `[8520,9000)`、零解/两解端点待核与策略不拉长、
部分覆盖 unknown/严格模式、草稿→新增忙会→409 拒绝→删除后创建成功、
撤回清缓存且草稿无忙段内容、忙闲接口递归无标题字段、跨账号 404 与输入校验、
种子周场景不变量。测试使用独立库 `ccdev_test`，每用例清表。

### 4.2 前端核心逻辑测试与构建（18 项全部通过）

```bash
cd /workspace/133-feature-2/frontend
./node_modules/.bin/vitest run      # 结果：Test Files 3 passed，Tests 18 passed
./node_modules/.bin/tsc --noEmit    # 结果：0 error
./node_modules/.bin/vite build      # 结果：built，dist 产出 index.html + assets
```

TS 引擎是 Python 引擎的同语义镜像，测试直接读取仓库根同一份
`tz/offset_table.json`，钉住锚点事实、布局拓扑与排程引擎事实
（A/B `30/45/60`、罚分排名、半开边界、跨午夜、端点待核、覆盖未知）；
布局测试额外断言
「同一连通组内每条片段的渲染列分母 `cols` 必须等于组宽」并模拟渲染矩形
校验垂直交叠片段水平不重叠（回归曾出现先处理片段用未定型列数导致长会
全宽覆盖、A1/A2 重叠的问题）。

### 4.3 端到端场景脚本（对运行中的真实服务发 HTTP，68 项全部通过）

先按 3.1 启动后端并确保已 `python -m app.seed`（种子已含排程数据），然后：

```bash
cd /workspace/133-feature-2
.venv/bin/python scripts/verify_scenarios.py
# 结果：SUMMARY: 68 passed, 0 failed；报告写入 VERIFICATION_REPORT.md
# 对 Docker/nginx 验收：BASE_URL=http://localhost:8080 .venv/bin/python scripts/verify_scenarios.py
```

脚本前 37 项为基线日历场景（锚点反解、种子布局、拖拽/修订/幂等/删桥一致性，
明细见报告第 1–37 行）；第 38–68 项为本批次共同空闲场景，实测覆盖题目收尾要求的
全部核对点：

- **交集**：HTTP 创建题目 A/B 例（A=Beta 本地 07:00–09:00 → UTC[0,120)；
  B=Gamma 前一日 19:30–20:30 → UTC[30,90)），30 分钟会、网格 15，
  候选恰为 `30/45/60`，起点 75 因 `[75,105)` 越 B 终点 90 被拒；
- **排名**：罚分表按各人源时区本地开始分钟命中，顺序实测
  `30(总罚 0) → 60(2，B 当地 20:00 命中 [1190,1440)) → 45(4，A 当地 07:45 命中 [460,470))`，
  并断言输出严格按 `(罚分总和, UTC 起点)` 升序；
- **一周稀疏忙段 + 跨午夜 + 部分覆盖未知**：种子周 669 网格点枚举得 21 可行，
  50 点因忙段剔除；独立用忙闲接口回放 11 个稀疏段逐候选复核零交叠；
  Chen 跨午夜夜班 `[8520,9000)` 产出候选且 22:00 罚分 5；周六 5 个候选
  `13860–13920` 因 Bo 覆盖终于 12960 被标 `coverage_unknown`；
- **查询工作**：`POST .../suggest` 返回 `suggestion_id`，`GET /api/scheduling/suggestions/{id}`
  回放一致；
- **提交前新增忙会**：临时同事授权后先建草稿并复核通过，再新增与候选
  `[45,75)` 完全重叠的忙段（修订 r1→r2），复核返回
  `busy_segment_conflict` 与区段键 `verify-newbusy-<批次>`，正式创建 409
  `DRAFT_REVALIDATION_FAILED` 且组织者/同事日历均无事件；删除忙段后复核恢复、
  创建 201 且只写组织者临时日历；
- **授权撤回与泄露字段**：撤回后建议缓存删除（`deleted_suggestion_caches≥1`）、
  缓存 GET 404、重算 403 `GRANT_REVOKED`、忙闲接口 403；草稿 GET 仍含组织者
  自填标题但不含忙段键；忙闲接口递归断言无 `title/description/event_uid` 等键，
  区间对象仅 `segment_key/start_utc_min/end_utc_min`，未授权账号 403；
- **端点规则与校验**：种子端点规则征询返回零候选且问题码为
  `ENDPOINT_NONEXISTENT`/`ENDPOINT_AMBIGUOUS`，两解候选 `[240,300]`；
  网格 0、窗倒置、罚分区间重叠、未知时区分别 422/422/422/400；
  临时征询与排程日历在脚本末尾级联清理。

### 4.4 浏览器交互说明

本容器内没有可用的无头浏览器，因此**未执行真实鼠标点击的浏览器自动化**；
UI 的正确性由 `tsc` 严格类型检查、生产构建、前后端同构的引擎/布局/排程单测
（18 项，含排程 A/B 与罚分排名回归）、以及 68 项真实 HTTP E2E
（其中 31 项覆盖排程 UI 调用的全部端点与草稿/撤回状态流）共同保证。
独立代码审查曾发现前端布局镜像在组宽定型前写入 `cols` 导致长会全宽覆盖、
A1/A2 重叠的 P0 缺陷，已修复并由上述回归测试与探针锁定。建议验收方按第 2 节
路径在浏览器中手工确认（日历交互代码位于
`frontend/src/components/DayColumn.tsx`、`EventModal.tsx`、
`AmbiguousChoiceDialog.tsx`；排程交互位于
`frontend/src/components/SchedulePlanner.tsx` 与
`frontend/src/components/schedule/ScheduleForm.tsx`）。

---

## 5. 时区与布局模型（题目要点的实现位置）

- **唯一偏移表**：[`tz/offset_table.json`](tz/offset_table.json)。坐标为自
  `epoch_utc=2026-01-01T00:00Z` 起算的 UTC 整数分钟；段为左闭右开
  `[start_utc_min, end_utc_min)`，`offset_min` 为整数分钟偏移；
  本地墙钟坐标 `local = utc + offset`。
  - `FIC-ALPHA`：`[-720,120) +60`、`[120,300) +120`（UTC 120 跳变，
    本地 `[180,240)` 空缺）、`[300,1058400) +60`（UTC 300 回拨，
    本地 `[360,420)` 重复，390 → UTC 270/+120 与 330/+60）。
  - 另有 `FIC-BETA`（+420 恒定）、`FIC-GAMMA`（-300 恒定）、
    `FIC-DELTA`（600/1200 双跳变）。覆盖范围外抛 `OutOfCoverage`，
    前后端均不回退浏览器时区。
- **反解语义**（`backend/app/tzengine.py` 与 `frontend/src/core/tz.ts` 同构）：
  对每个偏移段求墙钟区间包含关系；0 解 → `422 LOCAL_TIME_NONEXISTENT`；
  2 解且未选择 → `409 LOCAL_TIME_AMBIGUOUS` 并返回候选；
  前端弹窗提供「早一次/晚一次」显式选择，保存所选实际 UTC。
- **存储**：`events` 表保存 `uid`（唯一身份）、数值 `id`（事件号）、
  `start_utc_min/end_utc_min/duration_min`（BigInteger 整数分钟，
  CHECK 由服务层保证 end>start）、`created_zone_id`、`revision`。
- **切片**：`slice_event_to_day` 按显示区本地日界把事件投影拆分；
  跨午夜产生多日切片、同一 `uid`；每个几何片段的 UTC 端点随墙钟裁剪严格反推，
  保证 `local - utc = offset` 一致；回拨导致同一日内两段投影保留在同一
  slice 的 `geometry` 中。`GET /api/calendar/grid?zone_id=&start_date=&days=`
  返回每日 `slices`、异常带 `anomalies`、服务端布局报告与 UTC 冲突对。
- **分栏布局**（`backend/app/layout.py` / `frontend/src/core/layout.ts`）：
  半开交叠 `a.start < b.end && b.start < a.end`（end==next.start 不交叠）；
  交叠图并查集得到冲突连通组；组内按 `(start, end, event_no, key)` 排序，
  逐项取最小可用列（某列末段终点 ≤ 当前起点即可复用）；组列宽 = 贪心列数
  = 最大同时占用；`validate_layout_no_occlusion` 校验同列不遮挡与列数一致；
  `relayout_diff` 记录拖动/删桥前后列、组与几何变化。前端采用
  「每日全算、拖动后整日重排」路线（题目允许），诊断面板展示分组与重排范围。
- **冲突提示**：创建/编辑/移动响应返回 `conflicts`，网格用 UTC 真实交叠对
  标记红色冲突块；冲突不拒绝保存。
- **并发与幂等**：写请求可带 `operation_id`（或 `X-Operation-Id` 头）；
  `operations` 表记录请求哈希与首次响应，同号同载荷回放、同号异载荷 409；
  响应未知时 `GET /api/operations/{operation_id}` 查询。编辑携带
  `expected_revision`，不匹配返回 `409 REVISION_CONFLICT` 与当前事件，
  不覆盖旧数据；前端弹窗据此提示并加载最新版本。

## 6. 主要 API（OpenAPI：http://localhost:8000/docs）

`POST /api/auth/register|login`、`GET /api/auth/me`、`POST /api/auth/logout`；
`GET/POST /api/calendars`、`PATCH/DELETE /api/calendars/{id}`；
`GET /api/tz/table`、`GET /api/tz/zones`、`POST /api/tz/resolve-local`、
`GET /api/tz/utc-to-local`；
`GET /api/events`、`GET/POST /api/events`、`PATCH /api/events/{uid}`、
`POST /api/events/{uid}/move`、`DELETE /api/events/{uid}`；
`GET /api/calendar/grid`、`GET /api/calendar/day-layout`；
`GET /api/operations/{operation_id}`；`GET /api/health`。
除注册/登录/健康检查外均需 `Authorization: Bearer <token>`。

共同空闲建议（`/api/scheduling`，同样需登录；OpenAPI 见 `/docs` 的 `scheduling` 标签）：

- 征询配置：`GET/POST /api/scheduling/requests`、`GET/DELETE /api/scheduling/requests/{id}`、
  `POST /api/scheduling/requests/{id}/suggest`（body 可覆盖 `top_n`/`require_full_coverage`）、
  `GET /api/scheduling/suggestions/{suggestion_id}`（建议缓存查询）；
- 忙闲授权：`GET/POST /api/scheduling/grants`（授权人发起，按 `grantee_username`）、
  `POST /api/scheduling/grants/{id}/revoke`（授权人撤回，级联删建议缓存）；
- 已授权忙闲接口：`GET /api/scheduling/busy-free/{owner_id}`
  （仅 `revision`/`coverage_*`/`intervals[{segment_key,start_utc_min,end_utc_min}]`，无标题）；
  忙段/覆盖管理（所有者本人）：`GET/POST /api/scheduling/busy-blocks`、
  `DELETE /api/scheduling/busy-blocks/{segment_key}`、`PUT /api/scheduling/busy-coverage`；
- 邀请草稿：`GET/POST /api/scheduling/drafts`、`GET/DELETE /api/scheduling/drafts/{id}`、
  `POST /api/scheduling/drafts/{id}/revalidate`、
  `POST /api/scheduling/drafts/{id}/create-event`（服务端再次实时复核；
  失效返回 `409 DRAFT_REVALIDATION_FAILED` + 逐人失效区段，不写日历）。

## 7. 目录结构

```
133-feature-2/
├── docker-compose.yml          # db + backend + frontend 一键编排
├── .dockerignore
├── tz/offset_table.json        # 唯一虚构偏移表（前后端共用的事实源）
├── scripts/verify_scenarios.py # 68 项端到端场景验证（37 基线 + 31 排程），产出 VERIFICATION_REPORT.md
├── VERIFICATION_REPORT.md      # 最近一次实际验证报告（68/0）
├── backend/
│   ├── Dockerfile  entrypoint.sh  requirements.txt
│   ├── tests/                  # pytest 44 项（引擎/布局/API/种子/排程）
│   └── app/
│       ├── main.py config.py database.py models.py schemas.py
│       ├── security.py deps.py operations.py
│       ├── tzengine.py         # 时区引擎（权威）
│       ├── layout.py           # 分组分栏与重排差异
│       ├── scheduling.py       # 共同空闲纯引擎：工作窗解析/网格枚举/罚分排名/复核
│       ├── scheduling_service.py # 授权/冻结忙闲快照/建议缓存/草稿复核与创建
│       ├── calendar_service.py # 领域服务/切片/冲突
│       ├── seed.py             # 幂等种子（含排程授权/忙段/两个征询）
│       └── routers/            # auth/calendars/tz/events/calendar_view/operations/scheduling
└── frontend/
    ├── Dockerfile nginx.conf .dockerignore package.json vite.config.ts vitest.config.ts
    └── src/
        ├── main.tsx App.tsx styles.css
        ├── api/client.ts
        ├── core/tz.ts layout.ts scheduling.ts   # 与 Python 同构的引擎/布局/排程
        ├── core/*.test.ts                      # vitest 18 项
        ├── calendar/viewUtils.ts
        ├── utils/date.ts
        └── components/                  # Login/TopBar/Sidebar/CalendarGrid/DayColumn/
            ├── EventBlock/EventModal/Diagnostics/AmbiguousChoiceDialog
            ├── SchedulePlanner.tsx      # 共同空闲主视图（候选/草稿/授权/忙闲快照）
            └── schedule/ScheduleForm.tsx # 新建征询（工作区间/罚分表/A-B 示例）
```

## 8. 共同空闲建议（feature-2）模型与验收路径

### 8.1 领域规则与实现位置

- **坐标与算法**（`backend/app/scheduling.py`，前端镜像 `frontend/src/core/scheduling.ts`）：
  全部使用偏移表 epoch 起算的 UTC 整数分钟、半开区间。工作区间输入为
  `{start_date, start_min, end_date?, end_min, start_choice?, end_choice?}`；
  未给 `end_date` 且 `end_min < start_min` 时按跨午夜拆成当日
  `[start_min,1440)` 与次日 `[0,end_min)` 两片；两端点经 `tzengine` 反解：
  0 解 → `pending_verification/ENDPOINT_NONEXISTENT`，2 解且无显式策略 →
  `ENDPOINT_AMBIGUOUS`（带候选），给 `earlier/later/<utc>` 才取所选；
  **绝不取两解并集**。每个区间得到一个 UTC 窗，同人多段窗合并相交/相接段。
- **候选枚举**：`s_k = search_start + k*grid`，要求 `s_k + duration <= search_end`；
  整场必须被某一段**已确认**工作窗包含（`ws <= s 且 s+d <= we`），且对每个忙段
  满足半开不相交（`s < be 且 bs < s+d`；`end==start` 相接允许）。一周窗口、
  15 分钟网格仅 669 点，直接逐点核对（实现者选定的网格枚举路线；
  `stats` 记录网格点数与三类拒绝计数）。
- **罚分**：对每位参与者用其 `source_zone_id` 把候选 UTC 起点投影为本地
  当日分钟 `minute_of_day`，命中罚分区间表（半开、互不重叠，创建时校验）；
  未命中罚 0。排序键 `(sum(penalty_i), start_utc)` 升序后取 `top_n`。
  例子 A/B（零罚分）→ `[30,45,60]`；脚本 7.3 的档位 → `[30(0),60(2),45(4)]`。
- **忙闲授权与冻结修订**：`busy_grants`（grantor→grantee，active/revoked）、
  `busy_states`（每所有者 `revision` + 覆盖范围）、`busy_blocks`
  （仅 `segment_key/start/end`，**表结构无标题**）。`GET /busy-free/{owner}`
  要求所有者本人或有效授权，返回当时修订与区间；建议结果缓存
  `sched_suggestions` 保存计算时的逐人修订/哈希快照；撤回授权时删除该授权
  相关征询的全部建议缓存，后续 suggest 返回 403。
- **覆盖未知**：忙闲覆盖范围不覆盖整场时候选仍参与排名但打
  `coverage_unknown=true`（响应逐人 `coverage_inside`）；请求/计算可选
  `require_full_coverage=true` 把此类候选排除。种子周的周六候选即此情形。
- **草稿与提交前复核**：`POST /drafts` 只能基于缓存建议中实际返回的候选起点
  生成，草稿只存组织者标题/描述/日历/槽位与基线修订哈希；
  `POST /drafts/{id}/revalidate` 用最新工作窗与忙闲快照重算
  （`scheduling.check_slot`），返回逐人 `revision_changed`、`work_ok`、
  `overlapping_segments[{segment_key,start,end}]` 与状态；
  `POST /drafts/{id}/create-event` 服务端再核一次，不通过返回 409 且不创建，
  通过后只在**组织者自己的日历**建事件（复用事件服务的 UTC 直建路径），
  绝不写参与者日历。草稿持久化的 `last_check` 是脱敏摘要（仅区段键），
  撤回后草稿详情不含任何忙段坐标/键内容。

### 8.2 已实际执行的验证（本容器内）

- `backend`：`.venv/bin/python -m pytest tests/ -q` → **44 passed**（使用 `ccdev_test`）。
- `frontend`：`vitest run` → **18 passed**（3 个测试文件）；`tsc --noEmit` → 0 error；
  `vite build` → 成功产出 `dist/`。
- E2E：启动 uvicorn（`127.0.0.1:8000`，已 `python -m app.seed`）后运行
  `.venv/bin/python scripts/verify_scenarios.py` → **SUMMARY: 68 passed, 0 failed**，
  完整逐项表见 [`VERIFICATION_REPORT.md`](VERIFICATION_REPORT.md)（由脚本生成）。
- Docker：本验收容器内未安装 docker CLI，故未实际执行 `docker compose build`；
  但 compose/Dockerfile 为基线既有且本次新增文件均被 `COPY backend/ /app/` 与
  `COPY . .`（前端）自动包含，后端 entrypoint 的幂等 `app.seed` 已含排程种子，
  前端镜像构建执行 `npm run build`（本地同等命令已通过）。验收方可用
  `docker compose up --build` 一键复现，并以
  `BASE_URL=http://localhost:8080 .venv/bin/python scripts/verify_scenarios.py`
  对 nginx 入口跑同一套 68 项检查。
- 本容器无可用无头浏览器，未做真实鼠标自动化；排程 UI 的正确性由 tsc 严格检查、
  生产构建、同构引擎 6 项新单测与 31 项真实 HTTP E2E（含 UI 所调用的全部端点
  与状态流）共同保证；建议按第 2 节「共同空闲验收路径」在浏览器手工走查。
