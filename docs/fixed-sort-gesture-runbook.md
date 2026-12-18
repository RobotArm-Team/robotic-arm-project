# 固定位置分拣运行手册（手势触发，已验证）

适用链路：`gesture_to_action.ipynb`（板子）+ `dual_model_detector.py`（Windows）+ 固定取件点分拣。

## 0. 前置条件

- 板子、摄像头、机械臂供电正常；机械臂已退出自由模式。
- Windows 的 `.venv` 已安装 `ultralytics` / `torch`。
- 同一时间只运行一个检测器进程；同一时间摄像头只能被一个程序占用。

## 1. 板子（Jupyter，先启动）

打开 `arm_basic/gesture_to_action.ipynb`，重启内核，依次运行：

1. 第 1 格：环境与导入；
2. 第 2 格：`robot_agent`；
3. 第 3 格：启动 5005 接收端；
4. 第 4 格：启动 `GestureWorker`（摄像头 + 手势识别）；
   - 确认 `start: True`；
   - 确认日志有 `5005 接收端 在监听`；
5. 第 5 格（可选）：手势画面预览；
6. 第 6 格：启动手势循环，确认 `手势循环已启动`。

**保持内核运行，不要关闭。** 关闭内核等于关闭 5005 接收端和 5010 帧服务，检测器就收不到/发不出任何数据。

## 2. Windows（检测器，后启动）

在仓库根目录打开 cmd 或 PowerShell，使用**一行命令**（不要用反引号续行）：

```bat
.\.venv\Scripts\python.exe src\control\tools\dual_model_detector.py --frame-url http://192.168.137.100:5010/frame --callback-url http://192.168.137.100:5005/vision/detection --preview
```

启动成功的标志（默认只加载 v3）：

```
{"detector_event": "model_loaded", "role": "primary", "model": "block-full-v3-map32-best.pt", ...}
{"detector_event": "started", "mode": "primary_only", "consistency": false, ...}
```

启动初期出现 `vision_error ... 10061` 是正常的：5010 只在分拣动作期间启动。保持检测器运行，不要关闭。

### 可选：双模型兜底（`--dual`）

默认只用 v3。需要旧模型兜底与一致性校验时加 `--dual`：

```bat
.\.venv\Scripts\python.exe src\control\tools\dual_model_detector.py --dual --frame-url http://192.168.137.100:5010/frame --callback-url http://192.168.137.100:5005/vision/detection --preview
```

`--dual` 的行为：

- 主模型置信度 ≥ `--trust-confidence`（默认 0.80）的框直接采纳；
- 低于该值的框，同一帧再用兜底模型复核，只有同类别且框重叠（IoU≥0.2）才采纳；
- 复核不通过时丢弃该框，日志打印 `consistency_reject`，预览显示 `model: rejected`，机械臂会取消本次分拣而不是投错筐；
- 调试时可加 `--disable-consistency` 关闭校验，或用 `--trust-confidence 0.9` 调整门槛。

## 3. 测试固定分拣

1. 把积木放到**固定取件点**，尽量让**颜色边条朝向摄像头**（白色图标面朝上容易误判）；
2. 比 `PEACE`；
3. 预期日志：
   - 笔记本：`视觉帧服务启动 port=5010` → `YOLO 识别 <class> (conf=...) 确认` → 抓取投放 → `动作完成`；
   - 检测器：`vision_error` 停止，开始打印检测 JSON：
     `{"detections": [...], "class_id": "...", "confidence": ..., "detector_model": "primary"}`。

## 4. 停止

1. 笔记本第 7 格：停止手势循环、预览并归位；
2. 检测器窗口 `Ctrl+C`；
3. 先停检测器，再关内核。

## 5. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 检测器反复 `10061 连接被拒绝` | 5010 未启动（正常）或板子内核没开 | 保持检测器运行；先启动板子第 1–6 格 |
| 检测器 `404 Not Found` | 帧地址写成了 `5005/gesture/frame` | 改成 `http://192.168.137.100:5010/frame` |
| `10054 远程主机强迫关闭了一个现有连接` | 5005 服务被关闭或内核重启 | 确认第 1–4 格已运行且内核没关 |
| 日志“未收到任何检测回调”后取消分拣 | 检测器没跑、地址错或 5010 未就绪 | 检查检测器窗口与 `5010` 日志 |
| 类别误判 | 先看检测 JSON 的 `detector_model` | `fallback`：旧模型误判，加 `--fallback-min-confidence 0.85` 或 `--fallback-after 9999` 关闭兜底；`primary`：v3 对该姿态误判，调整积木朝向，并反馈给 vision owner 补充数据 |
| 日志出现 `consistency_reject`，预览显示 `model: rejected` | 主模型低置信结果与兜底模型不一致 | 这是保护行为，机械臂会取消分拣；调整积木朝向，或把该姿态反馈给 vision owner |
| 想保存检测日志 | 终端关闭后日志丢失 | cmd：命令后加 `> detector.log 2>&1`；PowerShell：加 `2>&1 | Tee-Object -FilePath detector.log` |

误判排查时，优先找这两行：

- 检测器：`{"detections": [...], "class_id": ..., "confidence": ..., "detector_model": ...}`；
- 笔记本：`YOLO 识别 <class> (conf=...) 确认`。
