# 结题交付与测试记录

本次从主线 e7845ef 检出代码，在 Windows、Python 3.12、Node 24、JDK 17 下复核。离线测试不连接机械臂。演示范围为四类积木的单块及多块平铺分拣。

## 成员与验收入口

| 成员 | 交付 | 可核对的代码与证据 |
| --- | --- | --- |
| 胡悦佳 | 手势与语音交互 | [手势测试](../src/gesture/tests)、[语音测试](../src/voice/tests) |
| 王奕涵 | 四类识别、模型部署、反馈数据处理 | [v4 独立评估](vision/TRAINING_FULL_BLOCK_V4_CORNERS.md)、[视觉门控](../src/vision/tests)、[反馈数据测试](../tools/test_feedback_dataset.py) |
| 杨静丽 | 坐标标定、抓取和连续分拣 | [定位说明](any-position-sorting.md)、[控制回归测试](../src/control/tests) |
| 刘益彤 | 管理平台、接口和设备状态 | [后端测试](../src/backend/src/test)、[前端测试](../src/web)、[接口说明](../api/README.md) |

## 本地复核

在仓库根目录进入独立 Python 环境，先执行 `python -m pip install -r requirements-test.txt`。各行从根目录独立运行。

| 检查 | 命令 | 结果 |
| --- | --- | --- |
| 手势与语音 | `python src/run_tests.py` | 45 通过 |
| 视觉、模拟控制及反馈数据 | `python -m pytest -q src/vision/tests src/control/tests tools` | 228 通过 |
| 前端 | `node --test src/web/*.test.js` | 13 通过 |
| 后端 | 在 src/backend 运行 `.\mvnw.cmd -B test`，Linux 下运行 `sh mvnw -B test` | 1 通过，1 跳过 |

合计 287 项通过，0 项失败，1 项跳过。另运行 `node --check src/web/app.js` 检查语法。后端使用 H2 内存数据库，VoiceStatusTests 仅在设置 CHECK_BOARD_VOICE=true 时运行，需要设备与语音服务。本次未做真机动作测试。

[自动检查配置](../.github/workflows/offline.yml)用于推送、拉取请求和手动运行。上述数字来自本地执行，云端结果请在 Actions 中核对。

## 现场验收

每组记录提交号、实际加载的模型、摆放位置、目标数量及原始帧。分别统计识别正确、成功夹起、正确入筐的次数与分母。原位置清空只能证明目标已移走。中断时记录目标间距、观察位偏差和停止原因，保留失败样本。按[需求基线](requirements/requirements-baseline.md)核对各项门槛。

## 视觉样本复核

在垃圾分拣页展开“识别反馈”，冻结稳定帧、选择候选或整帧漏检并保存。记录仅保存在当前浏览器，最多 40 条。导出后由人工复核，工具见 [feedback_dataset.py](../tools/feedback_dataset.py)。冻结图片不会暂停设备，反馈不会自动改变权重或下发动作。

[整块采集计划](vision/CAPTURE_PLAN_FULL_BLOCKS.md)对应以下离线流程。原图按正样本下的颜色子目录和负样本目录存放，输出使用新目录。负样本以目录为准，已有目标框时停止并要求复核。

~~~sh
python tools/stage_web_captures.py --source data/raw --output data/staged
python tools/prelabel_web_captures.py --source data/staged --output data/review --model models/block-full-v4-corners-best.pt
~~~

预标注需要安装 ultralytics，使用 CPU。人工复核可见的整个积木轮廓后，再用 prepare_yolo_dataset.py 导出。对导出的配置执行 `python tools/training_preflight.py --data data/processed/data.yaml`，检查类别顺序、三个划分、标签配对和框坐标。空标签用于背景，图片内容与漏标仍需人工检查。训练入口为 train_full_block_v4.py，需显式指定 --data 和 --device，CI 不运行训练。
