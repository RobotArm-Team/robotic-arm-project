# 视觉采集准备

本目录供 B 在 200DK 上补采彩色方块图片。采集程序只访问 USB 摄像头，不导入 `Arm_Lib`，也不发送舵机指令。相机标定仍按课程 `camera.ipynb` 在 C 配合下完成。

## 阶段性训练基线

现有 206 张课程图片曾以“实色面框”完成阶段性训练；该模型和报告只用于历史基线对照，不能作为正式分拣模型。正式数据集改为“完整方块外接框 + 地图背景负样本”，具体规则见[完整方块与地图背景补采执行清单](../../docs/vision/CAPTURE_PLAN_FULL_BLOCKS.md)。

训练依赖固定在 `requirements-train.txt`。本地数据、权重和训练图表均受 `.gitignore` 保护；脚本位于 `tools/prepare_yolo_dataset.py` 与 `tools/train_yolov8_baseline.py`。

## 当前可离线完成的准备

1. 在 Model Adapter 中将课程 206 张图片重新标注为完整方块外接框；不要复用实色面候选框。
2. 使用固定标签：`0=recyclable`、`1=hazardous`、`2=kitchen`、`3=other`。
3. 保留每批采集的会话目录和 `session.json`，后续按会话划分训练、验证、测试集。

## 连接 200DK 后

课程示例使用 200DK 的 eth1 地址 `192.168.137.100`。电脑有线网口应配置到同一网段，例如 `192.168.137.101/24`。实际连接成功后先执行只读检查：

```bash
cd /home/HwHiAiUser/RobotArm
python3 vision/check_200dk.py
python3 vision/check_200dk.py --probe-camera
```

第一条命令不打开摄像头；第二条仅读取一帧，不初始化机械臂。

采集程序使用 OpenCV 预览窗口。通过 MobaXterm 登录时保持右上角 X server 开启，并确认 `echo $DISPLAY` 有输出；否则预览窗口不会显示。

在课程相机标定完成并生成 `Camera_Cal/config/dp.bin` 后，按类别采集：

```bash
python3 vision/capture_blocks.py \
  --label recyclable \
  --session 20261113-s01 \
  --output /home/HwHiAiUser/RobotArm/data/raw/captures \
  --warp /home/HwHiAiUser/RobotArm/Camera_Cal/config/dp.bin
```

按空格或 `S` 保存当前图像，按 `Q` 或 `Esc` 退出。其他类别将 `--label` 改为 `hazardous`、`kitchen` 或 `other`。

程序把图片存入“会话/类别”目录，并连续编号，已有文件不会被覆盖。`session.json` 记录类别、相机编号、标定文件和保存数量。原始图片属于运行数据，应下载到本机备份，不提交到 Git；仓库 `.gitignore` 已忽略 `data/raw/`。

## 上传方式

连接恢复后，可在 MobaXterm 左侧 SFTP 面板将整个 `src/vision` 文件夹上传为：

```text
/home/HwHiAiUser/RobotArm/vision
```

上传后先运行 `check_200dk.py`。看到摄像头和依赖检查结果后，再决定是否开始标定或采集。

## 实时识别联调（不控制机械臂）

一次按键保存图片只用于采集和单帧验收。要实现“放入一个方块，稳定识别一次”的联调，运行两段独立程序：

1. 在 200DK 上以 `ros-arm-env` 启动只读取帧服务；它只开放 `GET /health` 和 `GET /frame`，不导入 `Arm_Lib`：

   ```bash
   /root/miniconda3/envs/ros-arm-env/bin/python vision/camera_frame_server.py --port 5010
   ```

2. 在有本地 YOLO 权重和 GPU 的开发电脑上运行检测器。它连续读取 200DK 画面，默认要求 5 帧中的至少 4 帧类别一致、置信度至少 0.50，且方块离开 3 帧后才允许下一次确认：

   ```powershell
   .\.venv\Scripts\python.exe src\vision\realtime_detector.py `
     --model models\block-baseline-v1-best.pt `
     --frame-url http://192.168.137.100:5010/frame `
     --preview
   ```

检测器会同时保留不同类别的框：在“一蓝一红一绿一黄”的课程场景中，可在同一个稳定窗口分别输出 4 条 `DetectionResult`。同一类别高度重叠的重复框会按 IoU 去重；当前版本每类确认一个方块，如需同时处理两个同色方块，需在后续版本加入目标跟踪 ID。检测器不会创建 `PickTask` 或控制机械臂。旧实色面权重会将地图色块误识别为方块，禁止用于自动分拣；应在完整方块模型训练并通过地图背景测试后再接入后端回调。

## 数据要求

标注框和采集目标以[彩色方块数据集标注规范](../../docs/vision/DATASET_ANNOTATION_GUIDE.md)为准。每次保存前改变方块的位置、角度或朝向，避免连续近重复帧；同时采集只有地图、垃圾桶图标和色块的负样本。当前项目目标为四类各至少 300 张有效完整方块图片；先完成课程图重标，再按差额补采。
