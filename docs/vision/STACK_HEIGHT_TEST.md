# 固定点 1–4 层只读测试

保持采集时的固定机位和取件点。允许四层顶部出画。仅适用 640×480 原图，网页截图或缩放图不可用。PC 在仓库根目录运行，按现场修改地址。

```powershell
python -m pip install numpy opencv-python
python tools/estimate_stack_height.py --frame-url http://192.168.137.100:5010/frame --preview
```

raw 为单帧，stable 要求收满 5 次采样且当前层数至少出现 4 次。Q 或 Ctrl+C 退出。只读取 JPEG，无动作回调。unknown 表示无法确认，不能当空台面。没有空台面标定，空桌也可能误报。重复获取同一张图也会累计票数。

先测空台面，再逐层加到四层、逐层取走，各停留 3 秒。换朝向再测，记录真实层数、稳定值及误判原图。重点看三四层交替、偏位、空桌误报。离线批处理可用 python tools/estimate_stack_height.py 图片目录 result.csv。
