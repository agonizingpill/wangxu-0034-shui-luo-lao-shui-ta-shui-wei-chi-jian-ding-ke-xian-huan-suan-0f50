# 水落 · 老水塔水位尺检定刻线换算

石岗水厂的老式站塔保留一处仅供复读的观察尺。交班人员过去靠印刷换算表抄记，换尺后仍常塞入老表、视差仍然可以入账、标杆端点外的估算也缺少说明。本服务根据记录的标准标杆水位建立曲线，管理旧尺退场、新尺封签，要求两名现场读者分别抄尺才发值班水位。数据是合成演示。

| 身份 | 业务 |
|---|---|
| admin | 入库实物尺、录标准标杆、换装封签和确认复读交接 |
| operator | 提交校准、开现场抄录板、记本人读数 |
| viewer | 查看刻度尺、校准回执和交接记录 |

## 一班操作

1. 08:00 取观察塔 `SHG-T01` 的新尺 `SHG-A` 和标杆记录。
2. 08:05 查看 0 至 500 刻度的六个参考点，确认覆盖 250 至 3000 mm。
3. 08:10 提交 `SHG-A` 的校准作业，等待生成各刻线区间的多项式。
4. 08:13 主管装好尺并写封签号，观察塔的现役唯一归属变为新尺。
5. 08:17 值班员新开 `SLATE-AM`，在尺 247.0 刻登记一条人工尺档。
6. 08:20 第二读者抄为 250.0，换算相差超过 8 mm，交接拒绝。
7. 08:22 第二读者复看刻线，登记 247.5 的新签条，保留早一条记录。
8. 08:26 两独立读者差距合格，主管签发物理水位并封存交接。
9. 若后续换 `SHG-B`，仍未签的旧尺记录不得补签，两尺历史和已签交接仍可查询。

seed 预置观察塔、两把待安装尺和两组标杆数据。实际现场动作使用 API。

## 运行

```sh
cp .env.example .env
docker compose config --quiet
docker compose up -d --build --wait
docker compose exec -T backend python -m scripts.seed_demo
```

用 `docker compose port gateway 80` 获取地址。连通和字段分别查 `GET /health` 与 `GET /openapi.json`。调用 `POST /auth/login` 提交 `username`、`password` 获取令牌，后续用 Bearer Token。演示账号为 `admin`、`operator`、`viewer`，密码分别为 `admin-wangxu-demo`、`operator-wangxu-demo`、`viewer-wangxu-demo`。

查 `GET /towers/SHG-T01/strips`。依次通过 `POST /gauge-strips/{code}/calibration`、`GET /jobs/{id}`、`POST /gauge-strips/{code}/exchange` 确定安装。 `POST /towers/{code}/field-visits` 开观察板，经两条 `POST /field-visits/{code}/readings` 后管理员调用 `/handoff`。

## 旧纸带复原

老纸带上每笔只有抄读时刻、候选刻度和各自的辨认把握。`POST /towers/{code}/paper-tapes` 先把纸带钉到当年实际装上的尺及对应校准作业（必须在换装历史里），此后一律用那条曲线换算。逐笔 `POST /paper-tapes/{code}/entries` 登记原笔迹，两个独立读者各开一次离线辨字：`POST /paper-tapes/{code}/passes`、`POST /paper-tapes/{code}/passes/{pass_ref}/entries/{seq}/candidates`、`POST /paper-tapes/{code}/passes/{pass_ref}/sync`。

`POST /paper-tapes/{code}/solve` 按每分钟 10 mm 的物理上限整卷求一条水位线：每笔只选一个读数，全卷相邻两笔的换算水位差不得超过时间间隔乘 10 mm。求解器在所有连得通的路径里取辨认把握之和最大的一条，而不是逐笔取最清楚的字——最清楚的字连起来会超出速率、形成锯齿；也不做平滑，短峰只要速率允许就保留。回复的 `explanations` 逐笔列出为了这条整卷走得通的线舍掉了哪个读法，以及原因是贴邻速率（`rate_limit_at_neighbour`）还是整链取舍（`chain_balance`）。

迟到的辨字记录附着在**原笔**上，不会生成新笔；登记即把已解出的卷标为待重算并关闭当前派生水位，下一次 `solve` 从全部原笔和已同步候选整体重算，受牵连的前后段随之改变，报告里标明 `recomputed_after_late_reading` 与上一版次。读者发现某条候选读错时用 `DELETE /paper-tapes/{code}/passes/{pass_ref}/entries/{seq}/candidates?tick=...` 撤回，原候选保留 `voided_at` 时间戳而不删除。

若同一笔在两个已同步的离线辨字里没有任何共同候选（`conflict`），或已定读数无论如何都拼不出满足速率上限的整卷（`infeasible`），本次推断整体撤下：派生水位记录 `withdrawn_at` 关闭保留，原笔迹和候选一律不动，卷置为 `review`，需人工复核后 `POST /paper-tapes/{code}/reopen` 才能继续。`GET /paper-tapes/{code}` 同时返回当前与已撤下的记录。


| 技术 | 用途 |
|---|---|
| Python 3.12 / FastAPI | 设备、测量和复读交接 |
| SciPy / NumPy | 单调三次分段插值 |
| PostgreSQL | 观察塔、尺、标杆点、任务和交接 |
| Redis | worker 心跳 |
| Nginx | API 网关 |
| Compose | 五服务启动及健康检查 |

`.env.example` 含端口、PostgreSQL、JWT 和 demo 开关。初次 seed 可设置 `DEMO_ADMIN_PASSWORD`、`DEMO_OPERATOR_PASSWORD`、`DEMO_VIEWER_PASSWORD`。用 `SEED_DEMO=false` 停止自动样例。可进入 `backend/` 安装 `requirements.txt` 后，用 `DATABASE_URL`、`REDIS_URL`、`JWT_SECRET`、`PROJECT_ID` 启动 `uvicorn main:app` 和 `python -m core.queue_worker`。

## 项目和算法

PCHIP 用参考刻度点的单调差商决定节点斜率，再在相邻节点之间构造三次 Hermite 多项式，避免高阶全局拟合过冲。输入须至少五点、液位严格递增且覆盖整塔操作范围。worker 保存每段系数和输入 SHA-256，换装时复验摘要。读取按刻度查找对应弧段，拒绝两端外推；交接计算两个已转换水位的均值并限制差值在 8 mm 以内。

`backend/domain/` 包含塔尺、标杆、换装、现场、交接和旧纸带复原，`backend/migrations/` 是实体，`backend/core/` 是账户与作业。纸带求解与数据库无关，单测见 `backend/tests/test_tape_solver.py`，在 `backend/` 下运行 `python -m pytest tests`。实物尺状态枚举见 `domain/contracts.py` 和迁移 010。MIT License，见 [LICENSE](LICENSE)。

## 目录结构

```text
├── backend/                   FastAPI 应用、业务处理和后台任务
│   ├── main.py                应用入口，注册 API 路由并在启动时执行数据库迁移
│   ├── Dockerfile             构建 API 和 worker 共用的 Python 镜像
│   ├── requirements.txt       Python 依赖清单
│   ├── core/                  运行配置、权限、数据库、审计与任务队列
│   │   ├── config.py          读取数据库、Redis 和应用运行配置
│   │   ├── auth_routes.py     登录和身份查询接口
│   │   ├── jobs.py            后台任务入队与状态查询
│   │   └── queue_worker.py    从 PostgreSQL 取任务，执行后记录结果并更新 Redis 心跳
│   ├── domain/                水塔量尺登记、量尺更换、刻线换算和双人复读
│   │   ├── routes.py          业务 API 的路由入口
│   │   ├── reference_rods.py  读取用于标定的标准标杆记录
│   │   ├── level_curve.py     拟合标尺刻线到水位的换算曲线
│   │   ├── double_reading.py  校验现场两名读者的独立读数
│   │   ├── level_handoffs.py  生成可追溯的水位交班记录
│   │   ├── tape_solver.py     按 10 mm/min 速率上限整卷求最高把握水位线
│   │   ├── tape_reconstruction.py 旧纸带登记、整卷重算与推断撤回
│   │   ├── tape_routes.py     旧纸带复原文 API
│   │   ├── tasks.py           为 worker 注册本项目的异步任务
│   │   └── seed.py            准备业务演示数据
│   ├── tests/                 不依赖数据库的纸带求解单测
│   ├── migrations/            按编号执行的 PostgreSQL 迁移，覆盖水塔量尺、更换记录及值班水位
│   │   └── 001_core.sql       创建账号、审计事件和任务队列表
│   └── scripts/               演示环境初始化命令
│       └── seed_demo.py       初始化演示账号并导入业务样例
├── gateway/                   Nginx 网关配置
│   └── default.conf           转发 HTTP 请求到 API，并限制登录频率
├── .env.example               本地启动所需的环境变量示例
└── docker-compose.yml         编排网关、API、worker、PostgreSQL 与 Redis
```
