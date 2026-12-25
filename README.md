# 智能机械臂垃圾分拣与管理系统

> 以彩色方块模拟四类垃圾，完成「摄像头识别 → 手眼标定 → 机械臂抓取投放 → 事件落库 → Web 看板」的可审计闭环，并支持手势与语音两种扩展交互。
>
> 课程实训四人小组项目 · 仓库地址：https://github.com/RobotArm-Team/robotic-arm-project
>
> 技术栈：YOLOv8 · MediaPipe · Vosk · Arm_Lib · Spring Boot

---

[交付与测试记录](docs/VERIFICATION.md) · [v4 评估与权重校验](docs/vision/TRAINING_FULL_BLOCK_V4_CORNERS.md) · [成员分工](#成员分工与许可证)

## 目录

- [系统概览](#系统概览)
- [功能完成情况与验证](#功能完成情况与验证)
- [环境要求](#环境要求)
- [克隆仓库](#克隆仓库)
- [服务与端口](#服务与端口)
- [快速开始：零硬件运行](#快速开始零硬件运行)
- [分模块运行说明](#分模块运行说明)
  - [E1 手势识别](#e1-手势识别)
  - [E2 语音控制](#e2-语音控制)
  - [F1 视觉识别](#f1-视觉识别)
  - [F2 机械臂控制](#f2-机械臂控制)
  - [F3/F4 后端与数据库](#f3f4-后端与数据库)
  - [Web 管理看板](#web-管理看板)
- [真机联调启动顺序](#真机联调启动顺序)
- [测试](#测试)
- [安全须知](#安全须知)
- [文档导航](#文档导航)
- [成员分工与许可证](#成员分工与许可证)

---

## 系统概览

**架构分工：操作电脑负责任务管理，Atlas 200I DK A2（200DK）执行分拣。**

```text
操作电脑（任务管理）                          Atlas 200I DK A2 + 外设（执行分拣）
────────────────────                          ──────────────────────────────────
5173 Web 看板（Node.js 代理）                 相机 5010 ──► 图像与手势输入
   │  /api/v1/*                                  │
   ▼                                             ▼
8080 Spring Boot 后端 ──► H2 / MySQL          5005 设备代理（robot_agent.py）
   │  任务与异常管理、识别快照回传                 白区检测、标定换算与动作检查
   │                                             │  Arm_Lib ──► 六舵机机械臂
   └─► 本机 YOLO 检测（回传检测快照）             ▲
       5010/frame ──► dual_model_detector.py     │
                                            5020 语音服务（麦克风与指令识别）
                                                 /voice-api/ 启停录音、取命令编号
```

四类垃圾与彩色方块的映射（检测纯色面和图文面，取整块方块可见轮廓）：

| 视觉类别 ID | 方块主色 | 垃圾类别 |
| --- | --- | --- |
| `recyclable` | 蓝色 | 可回收物 |
| `hazardous` | 红色 | 有害垃圾 |
| `kitchen` | 绿色 | 厨余垃圾 |
| `other` | 黄色 | 其他垃圾 |

**架构原则：** 手势与语音服务只输出命令编号，控制层统一检查急停状态、关节限位与目标位置；视觉只产出稳定检测结果，三者都**不直接控制舵机**，保证安全边界不被绕过。

---

## 功能完成情况与验证

| 需求项 | 已实现功能 | 可核对的结果 |
| --- | --- | --- |
| F1 视觉识别 | 检测纯色面和图文面，输出类别、置信度、框和中心点 | 实机识别四类方块，保留原帧反馈；v4 独立测试 mAP@0.5 = **0.994**，最低类别（厨余）召回率 94.1% |
| F2 动作分拣 | 支持单块和多块连续抓取；多点标定 + 二次曲面高度补偿 | 标定区有识别记录，全区域标定残差 ≤ 4.2 mm，偏位仅预览 |
| F3 管理看板 | 实时事件、分类统计、设备状态、任务回查与异常日志 | 6 个主视图接入四路服务，含分拣台叠加白区边界与抓取点 |
| F4 异常处理 | 间距过小拒抓、空夹重新定位、设备离线提示原因 | 实机触发间距保护与偏移停机，离线代理已模拟 |
| E1 手势互动 | 识别握拳、张掌、捏合等 7 类手势，按编号匹配动作 | 已验证手势判断与预设动作 |
| E2 语音控制 | 支持分类、跳舞、巡逻、鼓掌、挥手 | 语音已接入分拣，Vosk 离线识别 6 条演示指令 |

**验证范围**　当前演示覆盖单块和多块平铺分拣。视觉指标来自独立图片测试，设备调试和故障模拟分别记录。现场触发率、正确入筐率和延迟等指标需结合对应的试验次数及原始记录判读。

---

## 环境要求

项目分为**开发机（Windows / Linux PC）**与**板端（Atlas 200I DK A2，Ubuntu 22.04 aarch64）**两套运行环境：

| 组件 | 运行位置 | 依赖 |
| --- | --- | --- |
| 手势 / 语音单测、Mock 控制、Web 测试 | 任意机器 | Python ≥ 3.10、Node ≥ 18 |
| 手势实时识别 / 语音麦克风识别 | 板端（或带摄像头/麦克风的 PC） | `mediapipe`、`opencv-python`、`vosk`、`PyAudio` |
| YOLO 实时检测器 | Windows 开发机（CPU 亦可，CUDA 更快） | `torch`、`ultralytics`、`opencv-python` |
| 机械臂动作代理 `robot_agent.py` | 板端 | Python 标准库；真机需 `Arm_Lib`（UART 115200）与 ROS 2 `rclpy` |
| 管理后端 | 任意机器 | JDK ≥ 17（Maven 用仓库自带 `mvnw`） |
| Web 看板 | 任意机器 | Node ≥ 18（零第三方依赖） |

板端摄像头为 USB 广角摄像头（640×480 / 30fps），麦克风为 USB TO AUDIO 声卡；板端 Python 环境为 conda `ros-arm-env`，通过网线与开发机直连（`192.168.137.100`）。

---

## 克隆仓库

部分模型权重使用 **Git LFS** 管理，克隆前先安装 LFS：

```bash
git lfs install
git clone https://github.com/RobotArm-Team/robotic-arm-project.git
cd robotic-arm-project
git lfs pull
```

手势模型（`src/gesture/models/*.task`）与 Vosk 中文模型（`src/voice/models/vosk-cn`）已直接纳入 git，克隆即用、无需额外下载。

---

## 服务与端口

| 端口 | 服务 | 运行位置 | 入口 |
| --- | --- | --- | --- |
| `5005` | 机械臂动作代理 / 视觉结果接收端 | 板端 | `src/control/robot_agent.py` |
| `5010` | 纯相机取帧服务（仅 `/health`、`/frame`） | 板端 | `src/vision/camera_frame_server.py` |
| `5020` | 语音识别 HTTP 服务 | 板端 | `src/voice/service.py` |
| `8080` | Java 管理后端 `/api/v1` | 开发机或服务器 | `src/backend`（`mvnw`） |
| `5173` | Web 管理看板 | 开发机 | `src/web/server.mjs` |

Web 看板通过同源反向代理对接后端与语音服务（`/api/v1/*` → `8080`，`/voice-api/*` → `5020`，启停录音与获取命令编号），无需 CORS。

---

## 快速开始：零硬件运行

无需摄像头、机械臂、麦克风，即可验证核心逻辑与 Mock 控制：

```bash
# 1) 手势 + 语音单元测试（45 项，仅标准库）
cd src
python run_tests.py

# 2) 控制模块测试（Mock 控制器 + 安全门禁，无需硬件）
cd ..
python -m pip install -r requirements-test.txt
python -m pytest -q src/vision/tests src/control/tests tools/test_feedback_dataset.py

# 3) 前端单元测试（11 项）
cd src/web
node --test *.test.js
```

用 Mock 控制器体验动作接口：

```python
from src.control.arm import MockController

arm = MockController()
arm.move_home()
arm.move_joint(1, 120.0, 500)
arm.close_gripper(); arm.open_gripper()
print(arm.read_servo_state())
arm.emergency_stop()
```

---

## 分模块运行说明

### E1 手势识别

采用 MediaPipe 官方预训练 `GestureRecognizer`；官方模型未覆盖的捏合手势，通过 21 个关键点比较指尖、指节到手腕的距离比例补判。识别结果经置信度平滑与「5 帧中至少 4 帧一致 + 下发后冷却 10 秒」确认后，输出 `GestureCommand` JSON（含 `gesture_code`）。**只输出编号，不控舵机。**

```bash
cd src
pip install -r gesture/requirements.txt

# 摄像头实时识别
python -m gesture.app --camera 0 --sink stdout --display

# 视频文件离线验证（无摄像头环境）
python -m gesture.app --video demo.mp4 --sink file --out commands.jsonl
```

7 类手势固定编号：`1=FIST`（握拳）、`2=OPEN_PALM`（张掌）、`3=POINT_UP`（食指向上）、`4=PEACE`（剪刀手）、`5=ROCK`、`6=PINCH`（捏合）、`7=THUMBS_UP`（点赞）。每次识别写入 `recognition_log.csv`，控制侧按编号查表执行安全动作。

> 相机共享：手势识别与视觉检测争用同一 USB 摄像头，切换前需先关闭占用服务，避免 `/dev/video0` 被抢占。

### E2 语音控制

默认 **Vosk 离线中文自由解码**，命中关键词才下发 `voice_code`，闲聊/噪声只显示不触发；按命令独立冷却。

```bash
cd src
pip install vosk PyAudio

# 真实麦克风识别
python -m voice.app --mic --debug

# 离线验证（无需麦克风，结果可复现）
python -m voice.app --wav-file sample.wav --debug
```

板端常驻 HTTP 服务（供 Web 前端轮询 `/status`、`/latest`）：

```bash
cd src
python -u -m voice.service --port 5020
```

答辩演示的 6 条有效语音指令（Vosk 离线识别文本 + 关键词匹配）：

| 编号 | 演示指令 | 编号 | 演示指令 |
| --- | --- | --- | --- |
| 01 | 帮我分类 | 04 | 再见 |
| 02 | 巡逻 / 巡视 / 巡检 | 05 | 机械舞 |
| 03 | 跳扭动舞 | 06 | 挥手 |

模块级 `VOICE_CODES`（`1=帮我分类`、`2=开始`、`3=暂停`、`4=复位`、`5=取消`、`6=急停`）按命令编号独立冷却 3 秒；板端演示动作则由 `src/jupyter/voice_to_action.ipynb` 轮询语音服务 `/latest`、按识别文本关键词绑定到机械臂动作（另含点头、摇头、鼓掌等，按动作冷却 2 秒）。语音服务本身只发布识别文本与命令编号，具体动作与急停由控制侧统一校验。

### F1 视觉识别

视觉链路分两段：**板端只取帧，开发机跑 YOLO**。板端帧服务不导入 `Arm_Lib`、不控制机械臂：

```bash
# 板端（ros-arm-env）：只开放 /health 与 /frame
/root/miniconda3/envs/ros-arm-env/bin/python src/vision/camera_frame_server.py --port 5010
```

开发机运行检测器（按置信度阈值默认 0.50 过滤、逐类取最优框并持续回调动作代理，由接收端 2 秒新鲜度窗口判定结果有效性）：

```powershell
.\.venv\Scripts\python.exe src\control\tools\dual_model_detector.py `
  --frame-url http://192.168.137.100:5010/frame `
  --callback-url http://192.168.137.100:5005/vision/detection `
  --preview
```

**模型与部署：** 板端 `robot_agent.py` 启动时若同级 `models/` 下存在 `block-full-v4-corners-best.onnx`，即自动加载 v4 白区服务（在 200DK 上运行）；上述开发机检测器默认加载 v3 权重 `block-full-v3-map32-best.pt`。模型从「只框纯色顶面」迭代为「整块积木可见轮廓」，v3 加入 32 张空地图抑制地图图标误检，v4 补采四角、侧面与部分出画的积木。454 张图片按 319/85/50 划分训练/验证/测试，v4 在 50 张独立测试集上的结果：

| mAP@0.5 | 精确率 | 召回率 | mAP@0.5:0.95 |
| --- | --- | --- | --- |
| 99.4% | 99.6% | 98.5% | 89.1% |

其中厨余类召回率 94.1%，其余三类均为 100%。采集、预标注与训练脚本见 `src/vision/README.md` 与 `tools/`。

### F2 机械臂控制

所有动作走 `ArmInterface`，由 `ARM_BACKEND` 选择 Mock 或真机：

```powershell
cd src
$env:ARM_BACKEND = "mock"   # 默认，无硬件可跑
# $env:ARM_BACKEND = "real" # 真机，需 Arm_Lib + UART 115200
```

板端动作代理 `robot_agent.py` 对外提供 HTTP 接口（健康检查、动作触发、手势联动、视觉结果接收），支持演练模式：

```bash
cd src/control
python3 robot_agent.py                 # 正常驱动舵机（默认 5005）
ROBOT_DRY_RUN=1 python3 robot_agent.py # 演练模式：只记录不驱动
```

主要接口：`GET /health`、`GET /actions`、`POST /actions/<name>`、`POST /stop`、`GET /state`、`POST /vision/detection`、`GET /gesture/status`、`POST /gesture/control/start|stop`。安全门禁依次校验：急停 → 故障未清除 → 工作区越界 → 舵机角度限位（1/2/3/4/6 号为 0°–180°，5 号为 0°–270°）。

**标定与连续分拣：** 在白区均匀采点，用最小二乘拟合平面坐标并以二次曲面 `z(x,y)` 补偿不同位置高度，全区域标定残差 ≤ 4.2 mm；抓取后回到观察位重新取帧，结合夹爪反馈与原位置对比判断是否空夹，仅在原目标重新定位且安全检查通过时重抓一次，定位超时、类别冲突或回位仍超差则停止。

### F3/F4 后端与数据库

Java 17 + Spring Boot 4 + Spring Data JPA + Flyway + H2（可切 MySQL profile），表结构只由 Flyway 迁移创建：

```powershell
cd src/backend
.\mvnw.cmd test             # 编译并运行测试
.\mvnw.cmd spring-boot:run  # 启动，默认 http://localhost:8080/api/v1
```

H2 控制台：`http://localhost:8080/h2-console`（JDBC `jdbc:h2:file:./data/management`，用户 `sa`，密码空）。后端按 `taskId` 查询已有任务，相同编号重复提交返回原记录以避免重复创建；表结构由 Flyway 迁移管理，保存识别事件、动作结果、异常与系统状态。已实现接口：`/api/v1/health`、`/tasks`、`/tasks/{taskId}`、`/events`、`/statistics/summary`、`/safety/stop`，以及视觉、手势、语音、设备控制相关接口；可用 Swagger UI 查看对接，HTTP 字段以 `api/openapi.yaml` 为唯一事实来源。

### Web 管理看板

零第三方依赖的静态前端 + `/api` 反向代理（同源，无需 CORS）：

```bash
cd src/web
node server.mjs     # 或 npm start
# 浏览器打开 http://localhost:5173
```

---

## 真机联调启动顺序

以「手势触发固定位置分拣」为例（详细步骤见 [固定分拣运行手册](docs/fixed-sort-gesture-runbook.md)）：

1. **板端先启动**：在板端 Jupyter 打开 `gesture_to_action.ipynb`（仓库中对应 `src/jupyter/gesture_to_action.ipynb`），重启内核后依次运行第 1–6 格，启动 `robot_agent`、5005 接收端、`GestureWorker`（摄像头 + 手势识别）与手势循环，并保持内核运行。
2. **开发机后启动检测器**：运行上一节 `dual_model_detector.py` 命令，看到 `model_loaded` / `started` 即就绪。
3. **测试分拣**：把方块放到固定取件点（颜色边条朝向摄像头），比 `PEACE`；板端日志依次出现「视觉帧服务启动 → YOLO 识别确认 → 抓取投放 → 动作完成」。
4. **停止顺序**：先停手势循环并归位（笔记本第 7 格），再停检测器，最后关闭内核。

语音 / 任意位置分拣等 Notebook 入口见 `src/jupyter/`。

---

## 测试

从仓库根目录开始，每行命令独立执行。先在独立 Python 环境中运行 `python -m pip install -r requirements-test.txt`。后端使用 JDK 17，Windows 下请确认 `JAVA_HOME` 和 `javac` 指向同一套 JDK。详见[验证记录](docs/VERIFICATION.md)。

| 范围 | 命令 | 说明 |
| --- | --- | --- |
| 手势 + 语音 | `cd src && python run_tests.py` | 45 项，纯标准库，无需摄像头 |
| 手势（pytest） | `cd src/gesture && python -m pytest tests -v` | 几何分类、确认门控、时序平滑 |
| 控制 | `python -m pytest src/control/tests/ -q` | Mock 控制器、安全门禁、状态机 |
| 视觉门控 | `python -m pytest src/vision/tests -q` | 多帧稳定确认 |
| 反馈样本 | `python -m pytest tools/test_feedback_dataset.py -q` | 反馈导出、复核与合并 |
| 后端 | `cd src/backend && .\mvnw.cmd test` | JUnit 测试 |
| 前端 | `cd src/web && node --test *.test.js` | 11 项，Node 原生测试 |

功能验收标准（F1 视觉 / F2 任意位置分拣 / F3 看板 / F4 兜底 / E1 手势 / E2 语音）见 [需求基线](docs/requirements/requirements-baseline.md)。

---

## 安全须知

1. **急停最高优先级**：K2 物理急停或软件急停触发后，任何手势/语音/视觉命令都不得覆盖。
2. **未知状态 = 停止**：通信超时（2s）、堵转（3s）、心跳丢失（≥3）立即停臂；未通过工作区/角度/急停/故障检查的任务不得下发。
3. **分层隔离**：业务模块不直接调用 `Arm_Lib.Arm_Device`，须经统一控制接口；视觉只产出稳定检测，不驱动机械臂。
4. **真机测试有人值守**：旁边须有能按 K2 急停的人员，首次测试先用 `ROBOT_DRY_RUN=1` 演练。
5. **数据合规**：不采集与存储含个人信息的原始语音、手势数据，仅保留脱敏统计与必要的事件证据。
6. **范围边界**：不做动态传送带连续追踪、任意高度/堆叠三维抓取、透明/柔性/液体物体处理。

---

## 文档导航

| 内容 | 入口 |
| --- | --- |
| 需求基线与验收标准 | [docs/requirements/requirements-baseline.md](docs/requirements/requirements-baseline.md) |
| 系统架构与安全门禁 | [docs/architecture/system-architecture.md](docs/architecture/system-architecture.md) |
| 手势 / 语音动作映射 | [gesture-action-mapping.md](docs/architecture/gesture-action-mapping.md) · [voice-action-mapping.md](docs/architecture/voice-action-mapping.md) |
| Web 接口契约（OpenAPI 3.0） | [api/openapi.yaml](api/openapi.yaml) · [api/README.md](api/README.md) |
| 固定分拣运行手册 | [docs/fixed-sort-gesture-runbook.md](docs/fixed-sort-gesture-runbook.md) |
| 视觉数据集与训练基线 | [docs/vision/](docs/vision/) |
| 需求—任务—交付物追溯 | [docs/TRACEABILITY.md](docs/TRACEABILITY.md) |
| 变更日志 | [docs/CHANGELOG.md](docs/CHANGELOG.md) |

---

## 成员分工与许可证

| 成员 | 职责 | 交付与验证 | 工作量 |
| --- | --- | --- | --- |
| 胡悦佳 | 手势与语音交互 | 7 类手势、6 条语音指令，45 项单测通过 | 25% |
| 王奕涵 | 视觉识别与集成 | 四类垃圾识别、v4 板端部署，mAP@0.5 达 99.4% | 25% |
| 杨静丽 | 机械臂标定与分拣 | 多点标定、工作区内定位和多块平铺分拣 | 25% |
| 刘益彤 | 全栈管理平台 | 接入四路服务，支持任务回查与异常记录 | 25% |


本仓库采用 [Apache License 2.0](LICENSE)。课程材料的使用范围另见[材料说明](docs/course-reference/materials/README.md)。
