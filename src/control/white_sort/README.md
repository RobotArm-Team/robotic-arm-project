# 158 mm 白区分拣

本目录对应板上 Jupyter 的 `arm_basic/white_sort/`。相机跟随机械臂，观察位和摄像头安装方式变化后须重新标定。只测过 29 mm 立方体，其他高度会改变图像补偿和夹持位置。

## 运行

1. 在「垃圾分拣」打开摄像头，保持自动刷新。观察位偏离时，确认运动路径已清空后点「回到白区观察位」。核对青线和黑框重合，切勿在自由模式下分拣。
2. 关掉语音控制和手势控制。确认四个料筐与板上 `ANY_BINS` 姿态一致。红区是运动学估计不可达区，圆点是抓取中心。边线计入范围，判定采用积木中心。靠近边界时保持积木完整放在桌面上。
3. 人员离开运动范围后再点击「分拣一次」。执行期间不要挪动积木。连续分拣最多 10 件，每次等待稳定目标最多 25 秒。停止按钮中止后续指令，已发给舵机的指令可能继续执行。
4. 原位复核只判断三帧内原点 18 mm 范围是否还有识别物，请另行确认是否入筐。单次分拣失败后检查实际物体位置和板上 `robot_agent.log` 的夹爪读数。

## 文件和接口

- 在项目根目录、装有训练依赖及 onnx 和 onnxruntime 的环境中运行 `python src/vision/export_white_model.py models/block-full-v3-map32-best.onnx`。导出后自动比较 PyTorch 和 ONNX 的输出。
- 板端使用 Python、NumPy、OpenCV、onnxruntime 和原有 Arm_Lib。将导出的 ONNX 放在板上代理同级的 `models/`，将本目录和 `white_area_sort.ipynb` 放在代理同级。保留板上已有的语音、手势和料筐配置。修改标定后需在空闲时重载板上代理。
- `GET /api/v1/vision/status` 的 `camera.white` 给出新鲜度、边线、不可达区域及目标。坐标单位 mm，X 向右、Y 远离底座。目标与其他已识别物间距不足 50 mm 时拒抓。
- 网页通过 `POST /api/v1/robot/actions/{action}` 下发 `white_view`、`white_once`、`white_auto`，均可能移动机械臂。只读检查请使用实验本。离线测试命令为 `python -m unittest discover -s src/control/tests -p test_white_sort.py`。
