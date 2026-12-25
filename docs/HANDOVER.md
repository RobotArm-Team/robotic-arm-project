# 机械臂垃圾分拣项目交接文档

> 结题交接请先看[交付与测试记录](VERIFICATION.md)及[当前运行说明](../README.md)。下文保留早期环境、分支和调试记录。

> 2026-12-04 前端采集续接：独立分支 `codex/web-dataset-capture` 增加“垃圾分拣 → 数据采集”入口，浏览器从 `/api/v1/vision/frame` 下载正、负样本 JPG 及同名 LabelMe JSON，使用方法见 `src/web/DATASET_CAPTURE.md`。代码语法检查通过，尚未连接真实 200DK 做端到端采集测试。当前没有相机左右转的安全专用接口；需控制组确认舵机范围、观察位与标定后再开发。下一步由组员在连接板端后各采一张正、负样本核验下载及画面，再按会话批量采集和人工复核。

> 写给新的会话/接手者。最后更新：2026-11-27（中国时区）。
>
> 本文记录真实状态，不把“已识别”写成“已完成机械臂抓取”。开始任何物理动作前必须确认急停、工作空间和动作序列。

## 1. 项目在做什么

这是课程机械臂实训项目：摄像头识别桌面上的四类垃圾方块，再由机械臂逐一抓取并投放到对应垃圾桶。

四类及颜色映射如下：

| 视觉类别 ID | 方块主色 | 垃圾类别 |
| --- | --- | --- |
| `recyclable` | 蓝色 | 可回收物 |
| `hazardous` | 红色 | 有害垃圾 |
| `kitchen` | 绿色 | 厨余垃圾 |
| `other` | 黄色 | 其他垃圾 |

课程样品方块有六个面：通常两个大面为纯色，另外四面有图片与文字。当前采用**整块方块的外接框**训练/识别，而不是只框纯色顶面；目标是方块任意可见面都能分类。

最终链路应为：

```text
200DK 摄像头
  -> YOLO 识别（多方块/四类）
  -> 像素坐标标定为机械臂工作坐标
  -> 按类别生成 PickTask 队列
  -> 机械臂：预抓取 -> 下探 -> 夹取 -> 抬升 -> 对应垃圾桶 -> 松爪 -> 回安全位
```

## 2. 仓库、分支和安全工作目录

- 远程仓库：`https://github.com/RobotArm-Team/robotic-arm-project.git`
- 推荐用于完整联调的远程分支：`codex/integration-main-with-vision-clean`
- 该分支最后已推送提交：`183637e merge: update integration branch from latest main`
- 此提交已合并主分支最新的语音/后端/网页更新（当时的 `origin/main` 为 `ae70feb`），并保留 B 的多方块视觉逻辑。
- 本机曾创建的干净联调目录：`E:\Documents\ChatGPT\实训-联调完整代码`。它和原工作目录分开，目的是不碰原目录的未提交资料。

接手者应从干净克隆或该联调目录开始，而非强行切换一个有未提交文件的工作目录：

```powershell
git clone https://github.com/RobotArm-Team/robotic-arm-project.git robotic-arm-project
cd robotic-arm-project
git switch codex/integration-main-with-vision-clean
git pull --ff-only
```

原目录 `E:\Documents\ChatGPT\实训` 当时有以下**用户私有、未追踪文件**，不得删除、覆盖、`git clean` 或用强制切换破坏：

```text
_worklog_extract/
member-B-midterm-report.md
outputs/
src/control/                 # 当时是用户本地的未追踪版本
飞书知识库笔记/
```

## 3. 已完成的工作

### 3.1 资料和规划

- 已将获教师许可公开的课程资料整理进仓库的 `docs/course-reference/`。
- 已有项目分工、需求、架构、追踪和 B 的工作日志：
  - `docs/PROJECT_PLAN.md`（用户要求后续不要擅自修改）
  - `docs/worklog-B.md`
  - `docs/architecture/system-architecture.md`
  - `docs/vision/`
- 团队已经确认前后端由同一成员负责会更利于联调；B 是组长并主要承担集成/视觉推进。

### 3.2 数据集与训练

- 已完成 206 张课程方块图片的人工复核标注（四类、整块外接框），共约 469 个标注框。
- 初始“只框纯色顶面”的思路已废弃；当前标注框住可见方块整体。
- 训练基线权重曾在 B 本机存在：`models/block-baseline-v1-best.pt`。
  - 它被 `.gitignore` 忽略，不保证其他电脑或远程仓库具备该文件。
  - 交接时须先确认权重实际位置；没有权重就不能运行 YOLO 推理。
- 蓝色方块样本的实测结果曾出现正确的 `recyclable` 高置信度框，也有一次因手部遮挡出现重叠重复框；因此代码加入了同类 IoU 去重。

### 3.3 B 的视觉代码

位于 `src/vision/`：

- `camera_frame_server.py`：仅采集 200DK 摄像头，提供 `GET /health` 和 `GET /frame`，**不控制机械臂**。
- `capture_blocks.py`：辅助采集图像。
- `detection_gate.py`：多帧稳定确认门控。
- `realtime_detector.py`：本机 YOLO 实时推理；支持四类候选框、同类 IoU 去重、每类独立稳定确认、可选回调后端。
- `check_200dk.py` / `preview_capture.sh`：200DK 相机检查和预览辅助。
- `src/vision/tests/test_detection_gate.py`：门控单元测试。

关键行为：`realtime_detector.py` 不导入 `Arm_Lib`、不创建 PickTask、不会直接移动机械臂。它只输出/回传稳定的 `DetectionResult` JSON，例如：

```json
{
  "frame_id": "vision-…",
  "class_id": "recyclable",
  "confidence": 0.91,
  "bbox_px": [left, top, width, height],
  "center_px": [u, v],
  "inference_ms": 42.1
}
```

### 3.4 200DK/相机联通状态

- 设备 IP 曾为 `192.168.137.100`，B 的电脑网口为同一网段 `192.168.137.102/24`。
- SSH、ping 和相机取帧曾验证可用。
- 目标目录为 `/home/HwHiAiUser/RobotArm/vision`。
- 设备上机械臂相关 Python 环境曾使用：`/root/miniconda3/envs/ros-arm-env/bin/python`（Python 3.10）。
- 设备账号密码属于敏感信息；**不得写进仓库、日志、截图或交接文档**。用组内既有的安全渠道索取。

在 200DK 启动纯相机服务的示例（不会动机械臂）：

```bash
cd /home/HwHiAiUser/RobotArm
/root/miniconda3/envs/ros-arm-env/bin/python vision/camera_frame_server.py --port 5010
```

在装有权重的电脑启动本地预览推理示例：

```powershell
.\.venv\Scripts\python.exe src\vision\realtime_detector.py `
  --model models\block-baseline-v1-best.pt `
  --frame-url http://192.168.137.100:5010/frame `
  --preview
```

## 4. 最新联调接口状态

最新主分支增加了 Java 后端 `VisionController`：

- 文件：`src/backend/src/main/java/com/robotarm/management/api/VisionController.java`
- 识别回传：`POST /api/v1/vision/detections`
- 查看最新识别：`GET /api/v1/vision/latest`
- 状态：`GET /api/v1/vision/status`
- 类别表：`GET /api/v1/vision/classes`
- 摄像头启停：`POST /api/v1/vision/camera/start`、`POST /api/v1/vision/camera/stop`
- 取帧：`GET /api/v1/vision/frame`
- 排序请求：`POST /api/v1/vision/sort`，请求体为 `{ "class_id": "recyclable" }` 等。

为防止 Java 后端三秒超时把仍在画面内的目标视为离场，视觉脚本会对仍稳定可见的每类方块每秒重发一次最后的稳定结果。

**当前关键限制：** `VisionController` 使用单个 `latest` 引用，只会保存“最近一条”检测结果。即使视觉端在同一画面确认了四类方块，连续回传也会互相覆盖。因此：

- 当前已经具备“多类识别并回传”的视觉能力；
- 当前前后端接口**不能同时保存/展示四类方块**；
- 当前 `sort` 仍是“请求某一类别执行一次”的入口，尚不是自动队列。

这是下一步必须优先解决的集成缺口。

## 5. 当前未完成/卡点

### P0：让多方块结果成为真正的系统能力

1. 将 `VisionController.latest` 改成以 `class_id` 为键的检测集合（或新建 `/detections/batch` 接口）。
2. 明确请求/响应契约：每条检测需至少保留 `class_id`、置信度、框、中心像素、时间；可加入 `frame_id`。
3. 网页前端轮询/订阅该集合，并为四类都显示状态。
4. 机械臂控制端只从“已稳定、未处理、未过期”的检测生成任务；任务需按队列**串行**执行，绝不可四个同时发动作。
5. 同类多块是后续能力：当前视觉门控每类只保留置信度最高的一块。课程场景允许一类一个方块；若要支持同类多个，需要 object tracking / ID 和队列去重策略。

### P0：真实抓取与投放尚未实现

识别框的中心像素 `(u, v)` 不能直接拿去控制机械臂。还缺：

- 标定模块（建议 `src/control/calibration/calibrator.py`）：由课程 `camera.ipynb` / `data.ipynb` 数据求像素平面到桌面坐标变换。
- 固定垃圾桶坐标配置：四个类别的投放点、抓取高度、预抓取高度、回安全位。
- 动作序列（建议 `src/control/actions/sequences.py`）：预抓取、下探、夹爪闭合、抬升、移动、松爪、回位；全程有限位、超时、异常回位。
- 控制入口/ROS2 适配（规划位置 `src/control/ros2/arm_node.py`）。

没有这些内容，不应宣称已实现“识别后自动投放”。

### P1：完整前后端/硬件联调

- 后端 Maven 配置要求 JDK 17；B 的电脑当时只有 Java 8，构建出现 `invalid target release: 17`。安装/选中 JDK 17 后再运行 Maven。
- Web 端依赖 Node（B 的电脑已有 Node 24）。
- 200DK 上的 `robot_agent` 曾暴露过不安全的手势控制；不要为赶进度直接启动它或发送动作请求。先审查动作白名单、急停和工作空间限制。

## 6. 推荐的下一步执行顺序

1. **先同步联调分支**：按第 2 节克隆并切换 `codex/integration-main-with-vision-clean`。
2. **检查版本与依赖**：`git log -1 --oneline` 应看到 `183637e` 或其后续提交；后端使用 JDK 17。
3. **只做安全视觉验证**：启动 200DK 相机服务，在 PC 上运行 `realtime_detector.py --preview`；先用四种方块验证多个彩色框与类别。
4. **实现多结果后端契约**：先补 Java 单元测试，再改 `VisionController` 和网页。测试“同一帧四类结果均能读取”和“过期结果被正确清除”。
5. **接入自动任务队列（先 mock）**：检测集合 -> 去重 -> 串行 PickTask；模拟机械臂完成全流程，保证没有真实动作。
6. **完成标定与真实动作序列**：先低速、无方块、远离人体测试每一个姿态；再单块抓取；最后四类依次投放。
7. **端到端验收**：四类方块同时放在地图上，识别正确、任务顺序可见、每块投到正确桶、异常能停止且回安全位。

## 7. 绝对不要再踩的坑

1. **不要在 PowerShell 中使用 CMD 的 `call` 和 `&&` 语法。**
   - `call` 是 CMD 关键字；PowerShell 用 `& "路径"` 调用程序，命令分隔可用 `;`。
   - Conda 初始化后应在 Anaconda Prompt 或正确加载 `conda.bat` 的 shell 中运行。

2. **不要因为模型适配工具提示“没有 Conda”就重复安装 Anaconda。**
   - 当时已有多个 Conda 安装目录，工具只是不认识当前环境/路径。
   - 已成功激活课程环境 `model-adapter-tool`（Python 3.8.13）；问题是工具检测环境变量和网络提示，不是环境不存在。

3. **不要把 `model-adapter-tool.tar.gz` 当成解压后必定自动可发现。**
   - 应按课程安装说明放在对应 Anaconda 的 `envs` 目录并用对应安装目录的 Conda 激活；确认 `conda info -e` 实际显示该环境。

4. **模型适配工具的“网络连接异常”与 Conda 检测是两个问题。**
   - 不要反复换 shell 试图解决网络告警；可先在工具内手动标注/迁移，之后再排网络。

5. **不要手工从零标注 400+ 张图再开始训练。**
   - 先小批量精标训练基线，再“预标注 -> 人工校验/修改”，速度更快。
   - 但预标注不能盲信：已发现蓝色框偏长、偶尔多框；必须抽检全部并修正明显错误。

6. **不要把“顶面颜色框”与“整方块框”的标注标准混用。**
   - 已决定全数据集采用整块外接框；混用会降低训练一致性。

7. **不要让视觉脚本直接驱动机械臂。**
   - 视觉只产生稳定检测；控制侧负责标定、任务队列、安全检查和动作执行。

8. **不要默认一次只能识别一个方块。**
   - 视觉端已改成各类别独立门控；但后端最新接口仍只存一条结果，接手后需修成集合再做联调。

9. **不要直接用像素坐标当舵机/机械臂坐标。**
   - 必须先进行桌面标定并设置机械臂可达范围。

10. **不要在有用户未提交文件的原目录执行 `git clean`、`git reset --hard`、强制 checkout 或强制 pull。**
    - 使用干净克隆/独立 worktree；提交时只 `git add` 明确文件。

11. **不要把 GitHub PAT、设备密码、内网账号密码写到源码、文档、提交记录或截图。**
    - 对话里曾出现过敏感凭据；应视作已泄露并在可行时撤销/更换。今后使用 Git Credential Manager、SSH key 或安全渠道。

12. **不要把“能看到识别框”误写为“完成了抓取投放”。**
    - 当前完成的是数据、模型基线、相机链路和多类稳定识别的基础；标定、任务队列与真实动作闭环尚未验收。

## 8. 常用入口

- 项目总说明：`README.md`、`src/README.md`
- B 的过程记录：`docs/worklog-B.md`
- 视觉训练基线：`docs/vision/TRAINING_BASELINE_V1.md`
- 标注规范：`docs/vision/DATASET_ANNOTATION_GUIDE.md`
- 课程数据说明：`docs/vision/COURSE_DATASET_NOTES.md`
- 系统架构：`docs/architecture/system-architecture.md`
- 后端视觉接口：`src/backend/src/main/java/com/robotarm/management/api/VisionController.java`
- 实时视觉：`src/vision/realtime_detector.py`

接手时先阅读第 4、5、6 节，再决定改接口、接前端还是进入标定/控制阶段；不要跳过安全边界。

## v4 四角联调
- Git LFS 拉取后确认 models/block-full-v4-corners-best.onnx 的 SHA256 为 5FD6293234239CE4F71A3AE03EA21945ED929E33A18D76CFB2F1B002DA77827E。
- 把 ONNX 复制到板端 robot_agent.py 同级的 models/，同步本分支 robot_agent.py 和 white_sort/。启动服务前在同一终端执行 export WHITE_MODEL_V4=1，按原流程启动。核对看板显示 block-full-v4-corners-best。缺少文件时白区服务不会启动。取消变量并重启可恢复 v3，请保留原模型。
- 本地测试可用 realtime_detector.py 的 --model models/block-full-v4-corners-best.pt。50 张测试图 79 个目标，PT 的 P/R/mAP50/mAP50-95 为 0.996/0.985/0.994/0.891。板端 416 ONNX 已通过 CPU 零输入对照，尚未实机验收。先只观察四角、截断、有害类别和空地图，确认后再联调动作。

## 识别反馈联调
同步 src/control/white_sort 和 src/web，重启板端代理并刷新页面。沿用 WHITE_MODEL_V4=1。未确认目标仅虚线预览，最多五帧同位置三票，历史框只保留一帧。连续空帧每三秒最多增亮复查一次。原抓取条件保持不变。
垃圾分拣 → 识别反馈 → 冻结本帧 → 选择目标和错误类型 → 保存反馈。可选自动记录异常，间隔至少十秒。原始 JPEG 随状态返回，请仅在可信局域网使用。浏览器最多保存 40 条，受本机容量限制。导出 JSON 含 base64 原图、候选框、模型、帧号及反馈。漏检需补框，全部记录待复核，禁止直接训练。下一步检查板端延迟及真实漏检。

## 从反馈生成 v5 候选数据
需要 Pillow、PyYAML。使用项目根目录和新的英文输出目录。浏览器导出后运行以下示例，可在末尾追加多个 JSON 路径。

    python tools/feedback_dataset.py stage E:/RobotArmData/review01 E:/RobotArmData/white-review.json

先查看 report.json 的 errors 和 events。按 JPEG 内容去重，同图多次反馈只生成第一份视觉草稿，冲突需人工核对。动作失败只统计。使用标注工具打开 drafts，检查所有可见积木，补齐漏检并删除误框，保留同名 JPEG 和 JSON。四类为 recyclable、hazardous、kitchen、other。把复核完成的正样本 JSON 复制到 approved，确认整图无积木的空标注 JSON 复制到 negatives。未复核的留在 drafts。

    python tools/feedback_dataset.py merge E:/RobotArmData/review01 E:/RobotArmData/v4_dataset E:/RobotArmData/v5_dataset

仅新增训练图，自动跳过与基础集内容完全相同的 JPEG。近似帧仍需人工去重。请核对新增数量和类别。以下是显式 CPU 微调示例，使用已有训练脚本，需提前拉取 LFS 权重。没有自动启动或替换线上模型。

    python tools/train_yolov8_baseline.py --data E:/RobotArmData/v5_dataset/data.yaml --model models/block-full-v4-corners-best.pt --project E:/RobotArmData/runs --name v5-feedback-r1 --epochs 30 --workers 0 --device cpu

对照 v4 在同一测试集的结果，再用未参与训练的四角、空地图和视频检查误报及漏检。浏览器统计为当前本地记录次数，不能换算成实际错误率。
