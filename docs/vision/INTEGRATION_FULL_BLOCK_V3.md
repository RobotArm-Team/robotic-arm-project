# 完整方块 v3 只读联调

本分支携带 `models/block-full-v3-map32-best.pt`（SHA-256：`B10380C3DFF55E151E89AB42A7A2A5BF95DAF9E331F7C300904BA241A4A485F0`）。类别顺序固定为 `0=recyclable`、`1=hazardous`、`2=kitchen`、`3=other`。训练和测试记录见 [v3 报告](TRAINING_FULL_BLOCK_V3_MAP32.md)。原始采集照片和训练数据未上传仓库。

## 联调顺序

1. 组员拉取本分支，运行 `git lfs install` 和 `git lfs pull` 下载权重，再核对 SHA-256。PC 安装 `src/vision/requirements-train.txt` 的训练/推理依赖。
2. 200DK 只启动摄像头取帧服务 `src/vision/camera_frame_server.py`；不要运行机械臂动作代理。确认 `GET /health`、`GET /frame` 能返回画面。
3. 在 PC 仓库根目录运行（按实际相机地址替换 URL）：

   ```powershell
   python src/vision/realtime_detector.py `
     --model models/block-full-v3-map32-best.pt `
     --frame-url http://192.168.137.100:5010/frame `
     --preview
   ```

4. 先拍空地图，再依次放蓝、红、绿、黄方块，最后四块同时入画。记录是否误检地图图标、漏检整块方块、类别/框是否正确；保存新场景截图或视频供复核。
5. 仅在后端 `/api/v1/vision/detections` 契约核对后才显式加 `--callback-url`。默认命令只读取摄像头并在 PC 预览，不发机械臂动作。

本轮纯地图负样本只有 32 张，其中独立测试仅 3 张。测试中 v2 误检 3/3、v3 误检 0/3（conf=0.25）；仍需新光照和新相机帧作外部验证。当前权重不能作为真实抓取动作的安全许可。
