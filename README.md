# 智慧停车 · 无人值守收费系统

一套可直接运行的全栈停车收费演示系统：**车牌识别 → 自动计费 → 微信/支付宝扫码 → 道闸抬杆 → 车辆驶离回杆**，全流程无人干预，后台可实时查看车场态势与收费流水。

- 后端：Python 3.13 + FastAPI + SQLAlchemy 2.0
- 数据库：MySQL 8.0（可一键切换 SQLite）
- 前端：React 18 + TypeScript + Vite
- 图像处理：OpenCV 4.10 + HyperLPR3（ONNX 车牌检测/识别）

---

## 一、需求实现对照

| 需求 | 实现方式 |
| --- | --- |
| 模拟停车场收费、无人值守 | 入口/出口终端页，识别即建档、缴费即放行，无任何人工确认环节 |
| 微信 / 支付宝收费（模拟） | 统一收单服务，生成 `weixin://` / `https://qr.alipay.com/` 形态二维码，支付回调 HMAC 验签 + 幂等入账 |
| 一小时一元 | 计费引擎：`HOURLY_RATE_CENTS=100`、计费单位 60 分钟、向上取整，规则全部可配置 |
| 收费完毕抬杆 | 支付回调成功 → 道闸状态机 `CLOSED → OPENING → OPEN`，前端栏杆动画同步 |
| 车辆驶离后回杆 | 地感/雷达信号 `vehicle-passed` → `OPEN → CLOSING → CLOSED`，并把会话归档为「已离场」，另有超时兜底自动回杆 |
| 应用图像处理（Python） | 灰度 / Sobel / 形态学 / 轮廓几何筛选 / 底色 HSV 判别 / 标注，另附模板匹配 OCR 兜底；实验台可逐阶段看图 |
| 小型实物（后续） | 已按「设备无关」设计，见文末《对接小型实物》 |

---

## 二、快速开始

### 0. 一条命令跑起来（Windows，最省事）

**双击根目录的 `start.bat`**，其余全自动：

```
查找 Python 3.13（没有就自动下载安装）
  → 建/修复虚拟环境
  → 装依赖
  → 自动选数据库（有 MySQL 用 MySQL，没有就用 SQLite）
  → 起服务
  → 浏览器自动打开 http://localhost:8000
```

别人拿到项目**不需要预装任何东西**（连 Python 都可以没有），登录 `admin` / `Admin@12345`。

| 脚本 | 场景 | 需要装什么 |
|---|---|---|
| `start.bat` | **正常使用**，单端口 8000 打开完整界面 | 无（缺 Python 会自动装） |
| `start-backend.bat` | 只起后端，不自动开浏览器 | 无 |
| `start-frontend.bat` | 改前端代码时的 5173 热更新 | Node.js 18+ |
| `start-all.bat` | 后端 + 前端开发模式双窗口 | Node.js 18+ |
| `pack.bat` | 打一个可分发的 zip | 无 |

**关于 Python 版本与路径**（这是最初「闪退」的真正原因之一）：

- **不要求固定路径**。`scripts\python-env.bat` 会依次尝试：
  环境变量 `SMART_PARKING_PY` → `%LOCALAPPDATA%\Programs\Python\Python313` →
  `%ProgramFiles%\Python313` → `D:\dev_tools\python3.13` → `C:\Python313` → `py -3.13` 注册表登记项；
  全都没有就用 `winget` 或官方安装包装到 `%LOCALAPPDATA%\Programs\Python\Python313`。
- **但必须是大版本 3.13**（3.13.x 任意小版本）。因为 `opencv-python-headless 4.10.0.84`、
  `onnxruntime`、`pydantic-core 2.27.2` 没有 cp314/cp315 的轮子，3.14/3.15 下装不上。
- venv 不能跨机器拷贝（内部记录了绝对路径）。脚本检测到拿到的 `.venv` 跑不起来会自动删掉重建，
  所以整包复制也不会出错。

### 1. 数据库：默认零配置

`.env.example` 里 `DATABASE_URL` 是空的，表示**自动探测**：

| 情况 | 实际使用的库 |
|---|---|
| 本机有 MySQL 且 `root/123456` 可连 | MySQL `smart_parking` 库（自动建库建表） |
| 本机没有 MySQL，或账号密码不同 | 自动回退 `backend\storage\smart_parking.db`（SQLite，零安装） |

启动日志第一行会打印最终用了哪个库。想固定下来就在 `.env` 里显式写：

```ini
DATABASE_URL=mysql+pymysql://root:123456@127.0.0.1:3306/smart_parking?charset=utf8mb4
# 或
DATABASE_URL=sqlite:///./storage/smart_parking.db
```

> 两种库业务行为一致，都跑过完整链路（识别→计费→支付→抬杆→回杆）。

### 2. 后端（手动方式，适合调试）

```bash
cd backend

# 创建虚拟环境（务必 3.13）
D:\dev_tools\python3.13\python.exe -m venv .venv
.venv\Scripts\activate          # Windows
# source .venv/bin/activate     # macOS / Linux

# 安装依赖
pip install -r requirements.txt
pip install --no-deps hyperlpr3==0.1.3

# 生成配置（按需修改数据库账号）
copy .env.example .env

# 启动（自动建库、建表、初始化管理员与道闸）
python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

启动后：
- 接口文档：<http://localhost:8000/api/docs>
- 健康检查：<http://localhost:8000/api/health>、`/api/ready`

### 3. 前端（只在改界面时需要）

```bash
cd frontend
npm install
npm run dev
```

访问 <http://localhost:5173>，演示账号 `admin` / `Admin@12345`。

> 开发环境由 Vite 代理 `/api`、`/media`、`/ws` 到后端，Cookie 会话为同源，无跨域问题。
> 只是运行系统的话不用看这一节，`frontend/dist` 已构建好，8000 端口直接可用。

### 4. 生产模式（单端口）

```bash
cd frontend && npm run build     # 产物 frontend/dist
cd ../backend && python -m uvicorn app.main:app --host 0.0.0.0 --port 8000
```

后端检测到 `frontend/dist` 会自动挂载到 `/`，前后端同源，直接访问 <http://localhost:8000>。

### 5. 数据是「各机器独立」的（新环境从 0 开始是正常的）

数据库、抓拍图片都存在**本机**：用 MySQL 时在 `smart_parking` 库，用 SQLite 时在
`backend\storage\smart_parking.db`。打包时这两样都**故意不包含**（`.env` 也一样），
所以别人第一次打开时：

- 今日收入 ¥0.00、今日入场 0 次、7 日趋势空白、收费流水为空 —— **这是预期行为，不是故障**
- 本机造的数据（我的 ¥4.00、2 笔订单等）**不会**出现在对方页面上
- 对方做的每一笔操作只写进他自己的库，两边互不影响，也不会互相覆盖

如果只是想让对方的界面「看起来有数据」（截图、演示、答辩），有两种办法：

| 办法 | 做法 | 说明 |
|---|---|---|
| **一键生成演示数据**（推荐） | 双击 `demo-data.bat` | 按当前时间往前生成近 7 天的停车记录与支付流水（十几笔），幂等：已有 >3 条历史就跳过 |
| 直接带一份我的库 | 拷 `backend\storage\smart_parking.db` 给对方 | 需要对方也用 SQLite 且停掉服务后覆盖；只适合「完全复刻我的现场」，不适合多人各自测试 |

> 真要做「多人共享同一份数据」，那是另一个需求：要把后端部署成一台公网/局域网服务器，
> 所有人访问同一个地址（此时数据库只有一份）。当前是单机部署，不含这个能力。

---

## 三、系统架构

```
┌─────────────────────────── 前端（React + TS）───────────────────────────┐
│  运营总览  │  入口终端  │  出口终端  │  停车记录  │  收费流水  │  图像实验台  │
│                    手机支付页 /pay/:orderNo（扫码后打开）                │
└───────────────┬───────────────────────────────────┬────────────────────┘
                │ REST /api（Cookie: httpOnly JWT）  │ WebSocket /ws/live
┌───────────────▼───────────────────────────────────▼────────────────────┐
│                            FastAPI 应用层                              │
│  控制器 routes_*  →  服务层 services/*  →  仓储/ORM  →  MySQL           │
│                                                                        │
│  vision.py   车牌识别（OpenCV + ONNX + 模板 OCR 兜底）                  │
│  camera.py   模拟抓拍（合成车辆场景，可换 RTSP 抽帧）                    │
│  billing.py  计费引擎（1 元/小时、向上取整、免费时长、日封顶）            │
│  parking.py  入场建档 / 出场报价 / 放行 / 归档（事务边界）               │
│  payment.py  微信·支付宝收单、回调验签、幂等入账                         │
│  gate.py     道闸状态机 + 审计日志；main.py 内 0.5s 巡检推进             │
│  events.py   事件总线：业务线程 → WebSocket 广播 + system_events 持久化  │
└────────────────────────────────────────────────────────────────────────┘
```

### 目录结构

```
smartparking/
├── backend/
│   ├── app/
│   │   ├── core/           配置校验、错误体系、JSON 日志、JWT/口令散列
│   │   ├── db/             ORM 模型、版本化迁移、种子数据
│   │   ├── services/       视觉、计费、停车、支付、道闸、事件
│   │   ├── api/            控制器（认证/出入口/支付/道闸/统计/视觉/模拟器/WS）
│   │   └── main.py         生命周期、中间件、异常处理、静态资源
│   ├── models/             内置车牌识别 ONNX 模型（离线可用）
│   ├── storage/            抓拍快照与处理中间图（运行时生成，已 gitignore）
│   ├── requirements.txt
│   └── .env.example
└── frontend/
    └── src/
        ├── api/            类型化 fetch 封装（401 自动刷新重试）
        ├── hooks/          认证上下文、WebSocket 实时通道、Toast
        ├── components/     布局、道闸动画、事件流、通用 UI
        └── pages/          总览/入口/出口/记录/流水/实验台/手机支付
```

---

## 四、核心业务时序

### 入场（入口道闸）

1. 摄像头抓拍 → `POST /api/entry/recognize`
2. 识别车牌（置信度、底色、包围框）→ 生成标注图落盘
3. 校验：是否已在场（409）、车位是否已满（409）
4. 建立 `parking_sessions`（分配车位号）、累加 `vehicles` 到访次数
5. 入口道闸 `OPENING → OPEN`，写 `gate_events` 与 `system_events`，WS 广播
6. 车辆通过地感 → `POST /api/gates/GATE-IN/vehicle-passed` → 回杆

### 出场（出口道闸 + 收费）

1. 再次识别车牌 → `POST /api/exit/recognize`
2. 计算停车时长与费用（1 元/小时，不足 1 单位按 1 单位；最短 1 个单位）
3. 创建支付订单 → 返回二维码内容与手机支付页链接（5 分钟有效）
4. 支付成功（模拟网关 / 手机支付页 / 第三方回调 `POST /api/payments/notify`）
   → 订单置 `PAID` → 会话置 `PAID` → 出口道闸抬杆
5. 车辆通过 → 回杆，会话置 `EXITED`，车位释放
6. 兜底：开闸 8 秒内无地感信号，自动回杆并记 `AUTO_TIMEOUT` 事件

### 状态机

```
道闸：CLOSED ──识别/支付成功──▶ OPENING ──0.8s──▶ OPEN ──地感──▶ CLOSING ──0.8s──▶ CLOSED
                                                   └──超时 8s──▶ CLOSING

会话：PARKED ──出场识别──▶ EXITING ──支付成功──▶ PAID ──地感──▶ EXITED
                                     └──免费/0 元──▶ PAID
订单：PENDING ──回调──▶ PAID ／ PENDING ──超时──▶ EXPIRED ／ PENDING ──取消──▶ CANCELLED
```

---

## 五、接口一览

| 分类 | 方法与路径 | 说明 |
| --- | --- | --- |
| 认证 | `POST /api/auth/login` | 登录，下发 httpOnly `sp_access` + `sp_refresh` |
| | `POST /api/auth/refresh` | 刷新令牌（轮换，旧令牌立即失效） |
| | `POST /api/auth/logout` / `GET /api/auth/me` | 登出 / 当前用户 |
| 入口 | `POST /api/entry/recognize` | 上传抓拍图，识别并建档、抬杆 |
| | `POST /api/entry/manual` | 人工录入车牌（识别失败兜底） |
| 出口 | `POST /api/exit/recognize` | 上传抓拍图，识别 → 计费 → 生成订单 |
| | `POST /api/exit/quote` | 按车牌报价并生成订单 |
| 支付 | `POST /api/payments/orders` | 创建/复用待支付订单 |
| | `GET /api/payments/orders/{order_no}` | 查单（手机支付页用，无需登录） |
| | `POST /api/payments/orders/{order_no}/pay` | 模拟支付成功（网关回调） |
| | `POST /api/payments/notify` | 第三方异步通知，HMAC 验签 + 幂等 |
| 道闸 | `GET /api/gates` | 道闸状态列表 |
| | `POST /api/gates/{code}/open` / `close` | 人工抬杆 / 回杆 |
| | `POST /api/gates/{code}/vehicle-passed` | 地感信号：回杆 + 出口归档 |
| 运营 | `GET /api/sessions`、`/api/sessions/{id}` | 停车记录分页、详情（含订单） |
| | `GET /api/orders` | 收费流水分页 |
| | `GET /api/stats/overview`、`/stats/revenue`、`/stats/hourly` | 总览、近 N 日收入、今日分时入场 |
| | `GET /api/events`、`/api/gates/events` | 系统事件、道闸审计日志 |
| 视觉 | `POST /api/vision/analyze` | 处理链路逐阶段出图 + 多候选 |
| 模拟器 | `POST /api/sim/capture`、`/sim/entry`、`/sim/exit`、`/sim/cycle` | 无硬件演示全流程 |
| 实时 | `WS /ws/live` | 连接即推 snapshot，之后增量推事件 |
| 系统 | `GET /api/health`、`/api/ready` | 存活 / 就绪探针 |

所有错误统一结构：

```json
{ "error": { "code": "PLATE_NOT_RECOGNIZED", "message": "未能识别车牌…", "request_id": "a1b2c3" } }
```

---

## 六、图像处理流水线

```
抓拍图 → 解码 → 灰度化 → 高斯去噪 → Sobel 垂直边缘 → 形态学闭运算(+Otsu 二值化)
      → 轮廓提取（宽高比 2~6、面积占比 0.2%~25%、矩形度 > 0.5 筛选）
      → 深度学习检测（HyperLPR3 / ONNX）与识别 → 车牌底色 HSV 判别 → 标注输出
```

- 主引擎：HyperLPR3（YOLO 系检测 + CRNN 识别），模型内置于 `backend/models`，**离线可用**；
  对模拟抓拍图实测置信度 98%~99.7%。
- 兜底：模型缺失时自动切换「经典流水线 + 模板匹配 OCR」（连通域切字符 → 与 SimHei 渲染模板做
  `TM_CCOEFF_NORMED` 匹配），保证功能不中断。
- 可解释性：`/api/vision/analyze` 会落盘 6 张中间图（原图 / 灰度 / Sobel / 形态学 / 轮廓 / 标注），
  前端「图像实验台」逐张展示，便于课程讲解与参数调优。
- 模拟摄像头：`camera.py` 用 OpenCV/PIL 合成车尾场景（沥青噪点、车道线、车体、车牌、透视扰动、暗角），
  换真实设备时只需把 `camera.render()` 换成 RTSP 抽帧。

---

## 七、数据库设计

| 表 | 作用 | 关键字段 |
| --- | --- | --- |
| `operators` | 后台账号 | `username`、`password_hash`(PBKDF2-SHA256)、`role` |
| `refresh_tokens` | 刷新令牌（服务端存储，可吊销） | `token_hash`、`expires_at`、`revoked_at` |
| `vehicles` | 车辆档案 | `plate_no`(唯一)、`visit_count`、`last_seen_at` |
| `parking_sessions` | 停车会话（核心） | `plate_no`、`entry_time`、`exit_time`、`status`、`amount_cents`、快照 |
| `payment_orders` | 支付订单 | `order_no`(唯一)、`channel`、`amount_cents`、`status`、`trade_no`、`expires_at` |
| `gates` | 道闸 | `code`、`state`、`mode`、`auto_close_at` |
| `gate_events` | 道闸动作审计 | `action`、`trigger`、`operator` |
| `system_events` | 业务事件流（WS 同源） | `type`、`level`、`message`、`payload` |

- 金额统一用「分」存储（`amount_cents`），避免浮点误差。
- 迁移采用版本化执行器 `app/db/migrate.py`（`upgrade` / `downgrade` 成对），启动时自动应用到最新版本。
- 索引：`(status, entry_time)`、`(plate_no, status)`、`order_no`、`created_at` 等，覆盖列表与统计查询。

---

## 八、可选复用与自研边界

调研过 GitHub 现有方案，结论与取舍：

| 参考项目 | 复用情况 |
| --- | --- |
| [HyperLPR / HyperLPR3](https://github.com/szad670401/HyperLPR)（6.3k★） | **直接复用**：作为车牌识别推理引擎（pip `hyperlpr3` + 内置 ONNX 模型） |
| [vehicle-license-plate-recognition](https://github.com/DataXujing/vehicle-license-plate-recognition) | 参考其 OpenCV 预处理与字符分割思路，未直接引入（依赖 PyQt） |
| [OpenCV_3_License_Plate_Recognition_Python](https://github.com/MicrocontrollersAndMore/OpenCV_3_License_Plate_Recognition_Python) | 参考轮廓筛选与模板匹配策略，用于兜底 OCR |
| [ParkingCharging_hyperlpr](https://github.com/eagleqq/ParkingCharging_hyperlpr)（20★） | 业务闭环思路参考；其 Qt 单机架构不满足「前后端分离 + 数据库」，故未复用代码 |

未直接 fork 的原因：现成停车项目多为 PyQt/单机脚本或缺少支付/道闸状态机与可审计流水，
与「无人值守 + 三方支付 + 道闸联动 + 运营后台」的目标差异较大，按分层架构自研反而更可控。

---

## 九、安全与工程规范

- **认证**：JWT 访问令牌（15 分钟）+ 服务端存储的刷新令牌（7 天，轮换吊销）；
  令牌只放 httpOnly Cookie，**不入 localStorage、不进 URL**；登录失败 5 次/5 分钟限流。
- **配置**：全部来自环境变量，启动时集中校验；生产环境拒绝弱 `JWT_SECRET`、默认密码与通配 CORS。
- **错误**：类型化 `AppError` + 全局处理器，客户端只拿到规范错误码与 `request_id`，不泄露堆栈。
- **日志**：结构化 JSON + 请求 ID 贯穿；密码、令牌、签名等字段自动脱敏。
- **输入**：所有请求体 Pydantic 校验；上传限 8MB 且校验 MIME；车牌号白名单字符清洗。
- **支付**：回调 HMAC-SHA256 验签 + 订单状态机幂等（重复回调返回既有结果，不重复抬杆）。
- **数据库**：多步写入同事务；连接池 + `pool_pre_ping`；列表查询分页上限 100。
- **响应头**：`X-Content-Type-Options`、`X-Frame-Options`、`Referrer-Policy`；CORS 显式白名单。

---

## 十、对接小型实物（下一步）

系统已把「设备」抽象成三个可替换点，实物接入不需要改业务逻辑：

| 环节 | 当前模拟实现 | 实物替换方式 |
| --- | --- | --- |
| 摄像头 | `services/camera.py::render()` 合成图 | 树莓派/工控机 `cv2.VideoCapture("rtsp://…")` 抽帧，或 USB 摄像头 `cap.read()` |
| 道闸 | `services/gate.py` 状态机 + 前端动画 | 继电器模块（GPIO / 串口指令）驱动道闸电机；抬杆=`request_open`，回杆=`request_close` |
| 地感 | `POST /gates/{code}/vehicle-passed` | 地感线圈/红外对射/超声波接 GPIO 中断，触发同一接口 |

推荐实物清单（低成本方案）：树莓派 4B 或 ESP32-CAM + USB 摄像头、5V 继电器模块、
亚克力/3D 打印道闸模型（SG90 舵机模拟抬杆）、红外对射传感器模拟地感、12V 电源。
后端只需新增一个 `gpio_bridge.py` 订阅事件总线并下发串口指令，即可与现有 API 完全解耦。

---

## 十一、打包分发给别人

双击根目录 **`pack.bat`**（或 `python tools\package.py`），会在 `out\` 生成
`smart-parking-demo-<时间>.zip`（当前约 12 MB，解压后 18 MB）。把这个 zip 发出去即可。

### 打包内容清单

| 打包 | 说明 | 大小 |
|---|---|---|
| `start.bat` / `start-backend.bat` / `start-frontend.bat` / `start-all.bat` / `demo-data.bat` / `pack.bat` | 启动、造演示数据、打包入口 | 几 KB |
| `scripts\python-env.bat`、`run-backend.bat`、`open-when-ready.ps1` | Python 自检安装、后端启动、就绪后开浏览器 | 几 KB |
| `backend\app\` | 全部后端源码 | ~200 KB |
| `backend\models\.hyperlpr3\` | 车牌识别模型（**去掉就要联网下载**） | 18 MB |
| `backend\requirements.txt`、`.env.example` | 依赖清单与配置模板 | 几 KB |
| `backend\scripts\seed_demo.py` | 造演示数据 | 几 KB |
| `frontend\dist\` | **已构建的界面**（别人因此不用装 Node） | 260 KB |
| `frontend\src\` + `package.json` 等 | 前端源码（给需要改界面的人） | ~100 KB |
| `README.md`、`使用说明.txt` | 技术说明 + 小白版三步说明 | — |
| `tools\package.py` | 打包脚本本身 | 4 KB |

### 故意排除的内容

| 排除项 | 原因 |
|---|---|
| `backend\.venv\`（305 MB） | venv 内含绝对路径，跨机器必坏；对方首次启动会自动重建 |
| `frontend\node_modules\`（~80 MB） | `npm install` 可重建，且运行系统根本不需要 Node |
| `backend\.env` | 可能含真实密钥；改为启动时从 `.env.example` 生成 |
| `backend\storage\snapshots\`、`*.db` | 抓拍历史与本地数据库，属于运行数据 |
| `__pycache__`、`*.log`、`.git`、`.workbuddy` | 缓存与开发痕迹 |

> zip 由 Python 的 `zipfile` 生成（正斜杠路径 + UTF-8 文件名标记），
> 用 Windows 资源管理器、7-Zip、macOS 归档工具解压都不会乱码。
> 若用 `git archive` 自己打包，注意 `frontend/dist` 被 `.gitignore` 排除，需要单独补进去。

### 已经在别的电脑上验证过什么

把生成的 zip 解压到全新目录（模拟「没装 MySQL、没装 Node、没有 .env」）后实测：

- 自动探测 MySQL 失败 → 自动切到 SQLite，自动建表 + 播种管理员与两个道闸
- HyperLPR3 从包内 `models` 目录加载成功
- `http://localhost:8000/` 与 `/exit` 深链均返回 200
- 全链路：识别入场 → 96 分钟计费 2 元 → 微信下单 → 支付成功 → 抬杆 → 回杆归档

### 对方机器需要满足的

**什么都不需要预装。** 唯一硬要求是能联网（装 Python 依赖，约 100 MB 下载量）：

- 没有 Python 3.13 → 脚本自动 `winget` 安装，或从 python.org 下载安装包静默安装
- 装了但不在常见路径 → 设置环境变量 `SMART_PARKING_PY` 指向 `python.exe` 即可
- 完全离线环境 → 可把 `backend\.venv` 一起打包，但**必须在对方机器上同盘符同路径**解压，
  否则脚本检测到 venv 不可用会自动重建（重建就需要联网）

---

## 十二、已知限制

- 支付为**模拟网关**：不接真实商户号，二维码内容为真实格式但不由微信/支付宝受理。
- 单机部署：事件总线与道闸巡检是进程内实现，多实例部署需换成 Redis Pub/Sub + 分布式锁。
- 计费按自然时长向上取整，未实现跨零点分段费率、月卡/优惠券。
- 车牌识别对极端逆光、污损车牌的准确率取决于模型，生产环境建议叠加「识别失败 → 人工确认」流程（当前已有 `entry/manual` 接口）。
- SQLite 模式为单写者模型，适合演示与小流量；并发写入较多时请切 MySQL。
