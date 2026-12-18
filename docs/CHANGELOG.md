# 修改清单

本文件记录本项目自有文件（`src/control`、`src/jupyter` 及我们维护的文档）的修改。

## 2026-12-18

### 检测器默认改为只加载 v3

- 文件：`src/control/tools/dual_model_detector.py`
- 默认只加载 `block-full-v3-map32-best.pt`，直接采纳其结果，不加载旧模型、不做一致性校验；
- 新增 `--dual`：需要旧模型兜底与一致性校验时才启用；
- 回调格式不变，仍按 `robot_agent` 要求的 `detections` 批次发送；
- 验证：默认模式只出现 primary 的 `model_loaded`，`mode=primary_only`、`consistency=false`；`--dual` 下两个模型都加载，`mode=dual`。

## 2026-12-17

### 检测器：双模型一致性校验

- 文件：`src/control/tools/dual_model_detector.py`
- 内容：
  - 主模型仍为 `models/block-full-v3-map32-best.pt`，兜底仍为 `models/block-baseline-v1-best.pt`；
  - 新增一致性校验：主模型置信度低于 `--trust-confidence`（默认 0.80）时，同一帧调用兜底模型复核；
  - 仅当兜底模型给出**同类别且框重叠 IoU≥0.2** 时采纳主模型结果，否则丢弃该框；
  - 丢弃时打印 `consistency_reject` 事件，预览左上角显示 `model: rejected`；
  - 新增参数 `--trust-confidence`（默认 0.80）和 `--disable-consistency`；
  - 回调 payload 增加 `consistency` 字段（`checked` / `rejected` 数量），`robot_agent` 可忽略。
- 目的：宁可让机械臂取消分拣，也不按低置信的错误类别投错筐。

### 文档：固定分拣运行手册

- 文件：`docs/fixed-sort-gesture-runbook.md`（新增）
- 内容：板子 `gesture_to_action.ipynb` + Windows 双模型检测器的完整启动顺序、测试步骤、停止方式、常见问题和日志保存方法。

### Notebook：手势分拣说明修正

- 文件：`src/jupyter/gesture_to_action.ipynb`（本地与板子 `arm_basic/` 已同步）
- 内容：第 4 格检测器说明改为 `--frame-url http://192.168.137.100:5010/frame`，并注明模型为 v3 优先、旧模型兜底；修正原先误写成 `5005/gesture/frame` 的注释。

### Notebook：语音动作绑定

- 文件：`src/jupyter/voice_to_action.ipynb`（本地与板子 `arm_basic/` 已同步）
- 内容：
  - 不再绑定“开始 / 暂停 / 取消 / 急停”；
  - 改为读取语音服务 `/latest` 的识别文本并按关键词匹配：
    - `帮我分类`（或 `分类`）→ `sort_any` 任意位置分拣；
    - `跳舞` → `dance`；
    - `挥手` / `再见` → `wave`；
    - `复位` / `归位` → `home`；
  - 保留 `voice_code=1`（帮我分类）和 `voice_code=4`（复位）作为兜底；
  - 置信度门槛 0.55，同一动作 2 秒冷却，按 `(sequence, voice_code)` 去重；
  - 不修改 `src/voice`（A 侧）的任何代码，只读取 5020 的 `/latest`。
- 验证：在 Windows 侧用假 `ctrl` 执行 notebook 第 5 格，确认文本匹配、去重和冷却行为正确（`dance` / `sort_any` / `wave` 只各触发一次）。

### 语音演示动作（更新）

- 文件：`src/control/robot_agent.py`（本地与板子 `arm_basic/robot_agent.py` 已同步）
- 当前动作：
  - `nod` 点头：肘部与腕部小幅摆动 3 次；
  - `shake_head` 摇头：底座左右摆动 3 次；
  - `self_check` 自检：依次活动底座、肩、肘、腕和夹爪（语音绑定已移除，动作保留）；
  - `clap` 鼓掌：抬手后快速开合夹爪 4 次；
  - `bye` 转身挥手：底座向右转 90°，再挥手 3 次；
  - `scan` 巡视扫描：底座快速扫过桌面，时长约 1.8s；
  - `robot_dance` 机械舞：短促、带停顿的机械式姿态。
- 删除：`heart` 比心、`star` 画星星（动作不合理）。
- 安全说明：以上均为空中姿态，不接触桌面；巡视会转动底座，运行前确认桌面区域没有人手。
- 验证：Windows `ROBOT_DRY_RUN=1` 下依次执行 5 个动作，共 36 个姿态，1–4、6 号舵机角度均在 0–180 安全范围内。

### 语音绑定新增

- 文件：`src/jupyter/voice_to_action.ipynb`（本地与板子已同步）
- 新增文本关键词：
  - `点头` → `nod`；
  - `摇头` → `shake_head`；
  - `鼓掌` / `拍手` → `clap`；
  - `再见` / `拜拜` → `bye`（向右转 90° 后挥手）。
- 移除：`比心` / `画心` / `爱心`、`画星星` / `星星`、`自检` / `检查`。
- 保留但不显示：`复位` / `归位` → `home`，功能仍可用，只是不在界面命令列表和映射表中展示。
- 保留：帮我分类、跳舞、机械舞、巡视/扫描、挥手。
- 验证：全部关键词匹配通过；“再见”触发 `bye`，“自检”不再触发，`home` 不在映射表中显示。

### 验证

- `python -m py_compile src/control/tools/dual_model_detector.py` 通过；
- 一致性校验单元测试通过：同类别同位置采纳、类别不一致丢弃、位置不一致丢弃、高置信直接采纳；
- 真机验证：固定分拣链路可完成抓取投放；
- 已知问题：电池块白色电池面朝上、红边朝侧面时，v3 主模型以 0.54–0.70 置信度误判为 `recyclable`（`detector_model=primary`），属于 vision 模型训练数据问题，待 vision 负责人补充该姿态样本。
