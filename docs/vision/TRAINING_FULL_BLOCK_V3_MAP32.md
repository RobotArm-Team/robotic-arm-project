# 完整方块 + 32 张地图负样本训练报告（v3）

## 结果

2026-12-11 完成 `full-block-v3-map32-r1` 共 100 轮训练。最佳验证轮次为 90。独立测试集 37 张（66 个目标，其中 3 张纯地图负样本）：Precision=0.9608、Recall=0.9926、mAP50=0.9941、mAP50-95=0.9208。与 v2 的指标不可直接当作同集对照，因为本轮加入了新的拍摄数据并重新划分了测试集。

地图负样本专项（`imgsz=640`）：

| 范围 | 置信度 | v2 误检图片 | v3 误检图片 |
| --- | ---: | ---: | ---: |
| 预留测试负样本 3 张 | 0.25 | 3/3 | 0/3 |
| 预留测试负样本 3 张 | 0.50 | 3/3 | 0/3 |
| 全部地图负样本 32 张 | 0.25 | 31/32 | 0/32 |
| 全部地图负样本 32 张 | 0.50 | 29/32 | 0/32 |

全量 32 张里有 24 张用于训练、5 张用于验证，**不能把 0/32 当作独立泛化率**。真正独立的地图测试只有 3 张，尚不足以证明换光照、地图或摄像头后仍无误检。新权重不得直接触发机械臂抓取；上线前还需现场摄像头与安全动作联调。

## 数据与协议

- 原始复核来源：`E:\RobotArmData\full-block-review\` 历史整块框 206 张；`E:\RobotArmData\web-captures-20261211-review\` 本次 Web 采集，正样本 133 张、负样本 32 张。
- 排除 2 张完全被手遮住且无标注框的正样本；实际入集 369 张 = 206 历史正样本 + 131 新正样本 + 32 地图负样本，共 653 个方块框。
- 标注工具把 73 个正样本的 `flags` 改成布尔值。整理副本按文件名确认类别和正负类型，并修复元数据；16 个越界不足 2 像素的框裁到图片边界。原始复核目录未修改。
- 规范化 LabelMe：`data/raw/full-block-v3-20261211-reviewed/`，含 `source_manifest.csv` 和源文件 SHA-256。
- YOLO 数据：`data/processed/full-block-v3-20261211/`。近重复分组后按 7:2:1 划分，train/val/test 为 259/73/37；地图负样本分别 24/5/3。无完全相同图片跨集合，标签数值合法。
- `yolov8n.pt` 预训练起点；Ultralytics 8.4.211、PyTorch 2.6.0+cu124、RTX 4060 Laptop GPU；`imgsz=640`、`batch=16`、`epochs=100`、`patience=20`、`seed=20261211`。

训练在第 53 轮后遇到 `CUDNN_STATUS_BAD_PARAM_STREAM_MISMATCH` 中断；从 `last.pt` 的第 54 轮续训至第 100 轮。续训把 dataloader workers 改为 0，并在进程中禁用 cuDNN 卷积加速；Ultralytics 忽略了修改 AMP 的请求，仍按检查点保持 AMP=true。完整测试在训练结束后单独运行。

## 产物

- 最佳权重：`artifacts/training/full-block-v3-map32-r1/weights/best.pt`，SHA-256=`B10380C3DFF55E151E89AB42A7A2A5BF95DAF9E331F7C300904BA241A4A485F0`。
- 训练曲线与运行清单：`artifacts/training/full-block-v3-map32-r1/results.csv`、`run_manifest.json`。
- 独立测试：`artifacts/training/full-block-v3-map32-r1-test/`。
- 地图专项逐图记录：`outputs/full-block-v3-map32-evaluation/map_negative_predictions.csv` 与 `summary.json`。

下一步先用未进入本轮训练的新地图/不同光照或新相机帧做前向验证；通过后再替换前端演示用权重，保留旧权重回退。任何真实机械臂动作仍需标定、串行任务队列、急停与工作空间限制独立验收。
