#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""机械臂动作代理服务（仅标准库）。

在机械臂主机上运行，对外提供 HTTP 接口，供 Web 后端调用：
  GET  /health          健康检查
  GET  /actions         动作清单
  POST /actions/<name>  触发动作（202），同一时刻只允许一个动作
  POST /stop            停止当前动作并归位
  GET  /state           当前状态

手势识别（摄像头画面 + 手势类别）：
  GET  /gesture/status  识别服务状态 + 当前手势 + 历史
  GET  /gesture/latest  同上（仅手势部分，前端轮询用）
  GET  /gesture/frame   最新一帧带标注的 JPEG
  POST /gesture/start   开启识别（202）
  POST /gesture/stop    关闭识别（202）

手势 → 机械臂动作联动：
  POST /gesture/control/start  开启联动（同时自动开启识别，202）
  POST /gesture/control/stop   关闭联动（202）
  联动状态随 GET /gesture/status 的 control 字段返回

本地 YOLO 识别结果接入（分拣识别用）：
  POST /vision/detection  本地检测器回调，缓存最新一帧识别结果
  GET  /vision/latest     查看当前首选检测（调试用）

启动：
  python3 robot_agent.py                 # 正常驱动舵机
  ROBOT_DRY_RUN=1 python3 robot_agent.py # 演练模式，只记录不驱动
环境变量：
  ROBOT_AGENT_PORT  监听端口，默认 5005
"""
import json
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PORT = int(os.environ.get("ROBOT_AGENT_PORT", "5005"))
DRY_RUN = os.environ.get("ROBOT_DRY_RUN", "0") == "1"
LOG_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "robot_agent.log")

# 舵机 5 为底座旋转，脉宽范围更大（此处按原厂示例使用 0~270 语义）
P_HOME = [90, 90, 90, 90, 90, 90]
P_MOULD = [90, 130, 0, 0, 90]
P_TOP = [90, 80, 60, 50, 270]
P_BROWN = [90, 53, 30, 36, 270]
P_YELLOW = [64, 23, 68, 56, 270]
P_RED = [114, 22, 66, 56, 270]
P_GREEN = [134, 65, 20, 29, 270]
P_BLUE = [44, 65, 20, 28, 270]
P_FOLD = [90, 175, 1, 10, 90]
# 识别姿态：机械臂下探、摄像头俯视桌面（取自实训代码的"识别站" layer_4 角度）
P_INSPECT = [86, 122, 3, 6, 90]
# 分拣识别站位：与课程 demo 的识别站一致，摄像头俯视取件点
P_IDENTIFY = [86, 122, 3, 6, 90]
# 任意位置分拣：俯视更广的识别姿态（_calib/sort_calib.json 就是在此姿态下标定的）
P_ANY_INSPECT = [86, 118, 3, 2, 90]

# 垃圾分拣：取件点固定在桌面（P_BROWN），投放点按类别分筐。
# 筐位角度取自课程 demo（Clamp_blocks / build.ipynb）实测可用的真值。
P_PICK_TOP = P_TOP
P_PICK_DOWN = P_BROWN
# 手动示教的四个投放位。第六轴由夹爪开合逻辑单独控制。
ANY_BINS = {
    "recyclable": [36, 59, 21, 35, 89],
    "hazardous": [46, 39, 39, 46, 89],
    "kitchen": [140, 65, 12, 42, 89],
    "other": [131, 41, 37, 47, 89]
}

# 固定点抓取沿用取件时的腕部旋转，避免搬运时翻转夹爪。
P_BINS = {key: pose[:4] + [P_PICK_TOP[4]] for key, pose in ANY_BINS.items()}

# 颜色识别已改为本地 YOLO（vision/realtime_detector.py）：开发机拉 5010 帧推理，
# 结果通过 POST /vision/detection 回调写入下面的缓存；分拣时读缓存替代原 HSV 识别。
_yolo_lock = threading.Lock()
_yolo_latest = {"ts": 0.0, "payload": None}   # HTTP 线程写、动作线程读
_yolo_frame_shape_cache = None                 # 5010 帧分辨率（懒加载，标定用 640x480）
YOLO_MAX_AGE_S = 2.0          # 检测结果新鲜度：超过该时间视为无有效检测
YOLO_VALID_CLASSES = set(P_BINS.keys())  # YOLO 输出类名需命中 P_BINS（recyclable/hazardous/kitchen/other）
# 抓取高度随 y 的经验补偿：y≈0.18 时用 0.10；y≈0.157 时实测需降到 0.085。
# 拟合斜率 0.65，前侧最低 0.082，标定区仍用 0.10。
Z_PICK_REF = 0.18
Z_PICK_SLOPE = 0.65
Z_PICK_MIN = 0.085
# 像素 -> 机械臂坐标的标定文件（四点透视变换，见 _calib/sort_calib.json）
CALIB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "_calib", "sort_calib.json")
# 可抓取范围（xy 米），由四点标定 + 逆解可达性扫描得到
GRAB_AREA_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                              "_calib", "grab_area.json")


def in_grab_area(x, y):
    """目标 xy 是否落在标定的可抓取范围内；文件缺失时不拦截。"""
    try:
        with open(GRAB_AREA_PATH, "r", encoding="utf-8") as f:
            xmin, xmax, ymin, ymax = json.load(f)["xy_range"]
    except Exception:
        return True
    return xmin <= x <= xmax and ymin <= y <= ymax


SORT_CONFIRM_FRAMES = 3            # 分拣时连续多少帧同类才确认
SORT_LABELS = {
    "recyclable": "可回收物",
    "hazardous": "有害垃圾",
    "kitchen": "厨余垃圾",
    "other": "其他垃圾",
}
HIDDEN_ACTIONS = {"auto_sort", "white_once", "white_stack", "white_red_once", "white_auto", "white_view", "white_gesture"}

# 可选：若检测器仍回调 Java 后端（:8080/api/v1/vision/detections），把后端的
# /api/v1/vision/latest 地址填在这里，robot_agent 在缓存为空/过期时会主动拉取，
# 这样不必改动检测器的启动命令。
VISION_LATEST_URL = os.environ.get("VISION_LATEST_URL", "").strip()


def yolo_last_seen_age():
    """距上次收到检测回调的秒数；从未收到返回 None。"""
    with _yolo_lock:
        ts = _yolo_latest["ts"]
    return None if not ts else time.time() - ts


def yolo_ingest(payload):
    """检测结果写入入口：本地检测器 POST /vision/detection 或后端拉取都走这里。"""
    if not isinstance(payload, dict):
        return False
    if not isinstance(payload.get("detections"), list):
        return False
    with _yolo_lock:
        _yolo_latest["ts"] = time.time()
        _yolo_latest["payload"] = payload
    return True


def _yolo_valid_items(payload):
    """筛出类别可映射到料筐、且带像素中心的检测框。"""
    items = []
    for det in payload.get("detections") or []:
        if not isinstance(det, dict):
            continue
        if det.get("class_id") not in YOLO_VALID_CLASSES:
            continue
        center = det.get("center_px")
        if not isinstance(center, (list, tuple)) or len(center) != 2:
            continue
        items.append(det)
    return items


def vision_latest_detection():
    """从 Java 后端 /api/v1/vision/latest 拉取最近一次识别结果（未配置则跳过）。"""
    if not VISION_LATEST_URL:
        return None
    try:
        with urllib.request.urlopen(VISION_LATEST_URL, timeout=1.0) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None
    if body.get("stale"):
        return None
    detection = body.get("detection")
    return detection if isinstance(detection, dict) else None


def yolo_latest(max_age_s=YOLO_MAX_AGE_S):
    """最新一帧的有效检测，取检测器给出的首选框（离画面中心最近）；无则返回 None。

    返回 {"class_id", "confidence", "center_px", "bbox_px", "frame_id"}，
    其中 class_id 即 P_BINS 的键（recyclable/hazardous/kitchen/other）。
    """
    with _yolo_lock:
        ts = _yolo_latest["ts"]
        payload = _yolo_latest["payload"]
    if payload is None or time.time() - ts > max_age_s:
        payload = None
        pulled = vision_latest_detection()
        if pulled is not None and yolo_ingest(pulled):
            payload = pulled
        if payload is None:
            return None
    items = _yolo_valid_items(payload)
    if not items:
        return None
    primary = None
    if payload.get("class_id") in YOLO_VALID_CLASSES:
        center = payload.get("center_px")
        if isinstance(center, (list, tuple)) and len(center) == 2:
            primary = payload
    if primary is None:
        primary = items[0]
    return {
        "class_id": primary.get("class_id"),
        "confidence": primary.get("confidence"),
        "center_px": [float(primary["center_px"][0]), float(primary["center_px"][1])],
        "bbox_px": primary.get("bbox_px"),
        "frame_id": payload.get("frame_id"),
    }


def _yolo_frame_shape():
    """懒加载 5010 帧分辨率，用于把检测坐标缩放到标定用的 640x480。"""
    global _yolo_frame_shape_cache
    if _yolo_frame_shape_cache is not None:
        return _yolo_frame_shape_cache
    data = vision_frame()
    if not data:
        return None
    try:
        import cv2
        import numpy as np
        frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    except Exception:
        return None
    if frame is None:
        return None
    _yolo_frame_shape_cache = frame.shape[:2]
    return _yolo_frame_shape_cache


def yolo_center_in_calib(det):
    """把检测框像素中心缩放到标定坐标系（640x480）。"""
    cx, cy = det["center_px"]
    shape = _yolo_frame_shape()
    if not shape:
        return cx, cy
    h, w = shape
    if not w or not h:
        return cx, cy
    return cx * 640.0 / w, cy * 480.0 / h


DANCE_POSES = [
    [90, 60, 60, 90, 90, 90],
    [90, 120, 120, 90, 90, 90],
    [60, 90, 90, 120, 90, 90],
    [120, 90, 90, 60, 90, 90],
    [90, 90, 50, 130, 90, 90],
    [90, 90, 130, 50, 90, 90],
    [70, 110, 70, 110, 90, 90],
    [110, 70, 110, 70, 90, 90],
]


def log(msg):
    line = "%s %s" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line, flush=True)
    try:
        with open(LOG_PATH, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


class StopRequested(Exception):
    pass


class ArmController:
    def __init__(self):
        self.arm = None
        self.busy = False
        self.current = None
        self.last_error = None
        self.sort_class = "other"
        self.last_sort = None
        self.auto_cycles = 0
        self._stop = threading.Event()
        self._lock = threading.Lock()

    # ---------- 基础动作 ----------
    def _ensure_arm(self):
        if self.arm is None and not DRY_RUN:
            from Arm_Lib import Arm_Device
            self.arm = Arm_Device()
            time.sleep(0.2)
        return self.arm

    def _wait(self, seconds):
        """分片等待，便于被 /stop 及时打断。"""
        end = time.time() + seconds
        while time.time() < end:
            if self._stop.is_set():
                raise StopRequested()
            time.sleep(0.05)

    def _write6(self, pose, duration_ms=800):
        if self._stop.is_set():
            raise StopRequested()
        if DRY_RUN:
            log("[dry-run] write6 %s %dms" % (pose, duration_ms))
        else:
            arm = self._ensure_arm()
            arm.Arm_serial_servo_write6_array(pose, duration_ms)
        self._wait(duration_ms / 1000.0)

    def _clamp(self, closed):
        angle = 150 if closed else 60
        if self._stop.is_set():
            raise StopRequested()
        if DRY_RUN:
            log("[dry-run] clamp servo6 -> %d" % angle)
        else:
            arm = self._ensure_arm()
            arm.Arm_serial_servo_write(6, angle, 400)
        self._wait(0.4)

    def _move(self, pose5, duration_ms=1000):
        """与实训代码一致：前 5 个关节，第 5 个关节慢 1.2 倍。"""
        if self._stop.is_set():
            raise StopRequested()
        if DRY_RUN:
            log("[dry-run] move5 %s %dms" % (pose5, duration_ms))
            self._wait(duration_ms / 1000.0)
            return
        arm = self._ensure_arm()
        for i in range(5):
            sid = i + 1
            if self._stop.is_set():
                raise StopRequested()
            if sid == 5:
                arm.Arm_serial_servo_write(sid, pose5[i], int(duration_ms * 1.2))
            else:
                arm.Arm_serial_servo_write(sid, pose5[i], duration_ms)
            time.sleep(0.01)
        self._wait(duration_ms / 1000.0)

    # ---------- 具体动作 ----------
    def act_home(self):
        self._write6(P_HOME, 800)

    def act_clamp_open(self):
        self._clamp(False)

    def act_clamp_close(self):
        self._clamp(True)

    def act_dance(self):
        for _ in range(2):
            for pose in DANCE_POSES:
                self._write6(pose, 500)
        self._write6(P_HOME, 800)

    def act_stack(self):
        """把棕色积木依次叠到黄/红/绿/蓝方块上（对应 build.ipynb）。"""
        self._clamp(False)
        self._move(P_MOULD, 1000)
        for target in (P_YELLOW, P_RED, P_GREEN, P_BLUE):
            self._move(P_TOP, 1000)
            self._move(P_BROWN, 1000)
            self._clamp(True)
            self._move(P_TOP, 1000)
            self._move(target, 1000)
            self._clamp(False)
            self._move(P_TOP, 1000)
        self._clamp(False)
        self._move(P_MOULD, 1000)
        self._write6(P_HOME, 800)

    def act_wave(self):
        for _ in range(3):
            self._write6([90, 90, 40, 140, 90, 90], 500)
            self._write6([90, 90, 140, 40, 90, 90], 500)
        self._write6(P_HOME, 800)

    def act_fold(self):
        """收拢到初始折叠位（对应 gesture_to_action.ipynb 的 fold）。"""
        self._clamp(False)
        self._move(P_FOLD, 1000)

    def act_inspect(self):
        """下探到识别姿态，让摄像头正对桌面。"""
        self._clamp(False)
        self._move(P_INSPECT, 1500)

    # ---------- 语音演示动作（纯空中姿态，不接触桌面）----------
    def act_nod(self):
        """点头：肘部与腕部小幅上下摆动 3 次。"""
        self._write6([90, 90, 80, 100, 90, 90], 300)
        for _ in range(3):
            self._write6([90, 90, 95, 70, 90, 90], 260)
            self._write6([90, 90, 80, 100, 90, 90], 260)
        self._write6(P_HOME, 600)

    def act_shake_head(self):
        """摇头：底座左右摆动 3 次。"""
        self._write6([90, 90, 70, 110, 90, 90], 300)
        for _ in range(3):
            self._write6([76, 90, 70, 110, 90, 90], 260)
            self._write6([104, 90, 70, 110, 90, 90], 260)
        self._write6(P_HOME, 600)

    def act_self_check(self):
        """自检：依次活动底座、肩、肘、腕和夹爪。"""
        self._write6(P_HOME, 600)
        checks = [
            ([75, 90, 90, 90, 90, 90], [105, 90, 90, 90, 90, 90]),
            ([90, 80, 90, 90, 90, 90], [90, 100, 90, 90, 90, 90]),
            ([90, 90, 70, 90, 90, 90], [90, 90, 110, 90, 90, 90]),
            ([90, 90, 90, 70, 90, 90], [90, 90, 90, 110, 90, 90]),
        ]
        for low, high in checks:
            self._write6(low, 300)
            self._write6(high, 300)
            self._write6(P_HOME, 300)
        self.act_clamp_open()
        self.act_clamp_close()
        self.act_clamp_open()
        self._write6(P_HOME, 600)

    def act_clap(self):
        """鼓掌：抬手后快速开合夹爪 4 次。"""
        self._write6([90, 90, 70, 110, 90, 90], 500)
        for _ in range(4):
            self._clamp(True)
            self._clamp(False)
        self._write6(P_HOME, 600)

    def act_scan(self):
        """巡视：摄像头朝下，底座快速左右扫过桌面。"""
        self._move(P_ANY_INSPECT, 450)
        view = [60, P_ANY_INSPECT[1], P_ANY_INSPECT[2], P_ANY_INSPECT[3], P_ANY_INSPECT[4]]
        for _ in range(2):
            self._move(view, 400)
            view[0] = 180 - view[0]
        self._move(P_HOME, 500)

    def act_bye(self):
        """再见：底座向右转 90 度，再挥手 3 次。"""
        self._write6([90, 90, 60, 120, 90, 90], 600)
        self._write6([180, 90, 60, 120, 90, 90], 900)
        for _ in range(3):
            self._write6([180, 90, 40, 140, 90, 90], 400)
            self._write6([180, 90, 140, 40, 90, 90], 400)
        self._write6(P_HOME, 900)

    def act_robot_dance(self):
        """机械舞：短促、带停顿的机械式姿态。"""
        poses = [
            [90, 90, 50, 130, 90, 90],
            [70, 70, 70, 110, 90, 90],
            [110, 110, 110, 70, 90, 90],
            [90, 90, 130, 50, 90, 90],
            [75, 105, 75, 120, 90, 90],
            [105, 75, 105, 60, 90, 90],
        ]
        for _ in range(2):
            for pose in poses:
                self._write6(pose, 180)
                self._wait(0.12)
        self._write6(P_HOME, 800)

    ACTIONS = {
        "white_view": ("白区观察位", "act_white_view", 2),
        "white_stack": ("逐层分拣", "act_white_stack", 0),
        "white_red_once": ("三层红块单次测试", "act_white_red_once", 0),
        "white_once": ("白区单次分拣", "act_white_once", 19),
        "white_auto": ("白区连续分拣", "act_white_auto", 0),
        "white_gesture": ("剪刀手连续分拣", "act_white_gesture", 0),
        "home": ("归位", "act_home", 1),
        "dance": ("跳舞", "act_dance", 9),
        "stack": ("积木堆叠", "act_stack", 26),
        "wave": ("挥手", "act_wave", 4),
        "clamp_open": ("夹爪张开", "act_clamp_open", 1),
        "clamp_close": ("夹爪闭合", "act_clamp_close", 1),
        "fold": ("收拢", "act_fold", 3),
        "inspect": ("观察桌面", "act_inspect", 2),
        "sort": ("垃圾分拣", "act_sort", 12),
        "auto_sort": ("自动分拣模式", "act_auto_sort", 0),
        "sort_any": ("任意位置分拣", "act_sort_any", 12),
        "scan": ("巡视扫描", "act_scan", 4),
        "robot_dance": ("机械舞", "act_robot_dance", 5),
        "nod": ("点头", "act_nod", 2),
        "shake_head": ("摇头", "act_shake_head", 2),
        "self_check": ("自检", "act_self_check", 5),
        "clap": ("鼓掌", "act_clap", 4),
        "bye": ("转身挥手", "act_bye", 5),
    }

    # ---------- 调度 ----------
    def _detect_sort_class(self, deadline_s=4.0):
        """轮询本地 YOLO 识别结果，同一类别累计确认后返回垃圾类别；失败返回 None。"""
        votes = {}
        last_frame = None
        deadline = time.time() + deadline_s
        while time.time() < deadline:
            if self._stop.is_set():
                raise StopRequested()
            det = yolo_latest()
            if det is not None and det["frame_id"] != last_frame:
                last_frame = det["frame_id"]
                cls = det["class_id"]
                votes[cls] = votes.get(cls, 0) + 1
                if votes[cls] >= SORT_CONFIRM_FRAMES:
                    log("YOLO 识别 %s (conf=%.2f) 确认" %
                        (cls, float(det.get("confidence") or 0)))
                    return cls
            time.sleep(0.1)
        if votes:
            cls = max(votes, key=votes.get)
            log("YOLO 识别(投票) %s" % cls)
            return cls
        age = yolo_last_seen_age()
        if age is None:
            log("未收到任何检测回调：请确认开发机 realtime_detector 已启动，且 --callback-url "
                "指向 http://<板子IP>:5005/vision/detection")
        else:
            log("收到检测但无有效积木（最近一次 %.1fs 前）：请把积木放到识别视野内" % age)
        return None

    def act_sort(self):
        """识别分拣（眼在手上）：本地 YOLO 识别类别 -> 取件 -> 投放到对应料筐 -> 归位。"""
        _ensure_frame_source()             # 检测器需要能取到帧，幂等准备
        self._clamp(False)                 # 张开
        self._move(P_IDENTIFY, 900)        # 移到识别站位：摄像头俯视桌面取件点
        self._wait(0.25)                   # 等云台稳定（缩短）
        cls = self._detect_sort_class()    # 在识别站位取 YOLO 识别结果
        if cls is None or cls not in P_BINS:
            self.last_sort = {"ok": False, "class_id": None, "label": None,
                              "error": "未识别到积木（请把积木放到取件点）",
                              "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            log("未识别到积木，取消本次分拣（请把积木放到取件点）")
            self._move(P_HOME, 700)
            return
        self.sort_class = cls
        self.last_sort = {"ok": True, "class_id": cls, "label": SORT_LABELS[cls],
                          "error": None, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
        log("识别到固定分拣目标 %s，准备抓取" % cls)
        self._pick_and_place(cls)
        self._move(P_HOME, 700)            # 归位

    def _pick_and_place(self, cls):
        """抓取取件点积木并投放到 cls 对应料筐（不含识别与归位）。"""
        bin_pose = P_BINS[cls]
        log("分拣目标类别 %s，筐位 %s" % (cls, bin_pose))
        self._move(P_PICK_TOP, 750)        # 过渡到抓取姿态
        self._move(P_PICK_DOWN, 650)       # 下降到取件点
        self._clamp(True)                  # 夹紧
        self._wait(0.25)
        self._move(P_PICK_TOP, 750)        # 抬起
        # 绿色筐位：先高位对准底座方位再下降，避免运动轨迹扫到主体框
        if cls == "kitchen":
            bin_high = [bin_pose[0], P_PICK_TOP[1], P_PICK_TOP[2],
                        P_PICK_TOP[3], bin_pose[4]]
            self._move(bin_high, 600)
        self._move(bin_pose, 900)  # 固定分拣保持原投放姿态
        self._clamp(False)                 # 松开
        self._wait(0.4)                    # 等积木掉落（缩短）
        # 抬起（保持底座方位与末端朝向）让积木自由落下，避免归位时拖走
        lift = list(bin_pose)
        lift[1] = P_PICK_TOP[1]
        lift[2] = P_PICK_TOP[2]
        lift[3] = P_PICK_TOP[3]
        self._move(lift, 500)
        self._wait(0.15)

    def act_auto_sort(self):
        """自动分拣模式：循环识别固定取件点，有垃圾就分拣，直到 /stop 关闭。"""
        _ensure_frame_source()
        self._clamp(False)
        self._move(P_IDENTIFY, 900)
        self._wait(0.3)
        log("自动分拣模式已开启：持续识别固定取件点")
        while not self._stop.is_set():
            cls = self._detect_sort_class(deadline_s=1.2)
            if self._stop.is_set():
                raise StopRequested()
            if cls is None or cls not in P_BINS:
                self.last_sort = {"ok": False, "class_id": None, "label": None,
                                  "error": "取件点暂无垃圾，等待中",
                                  "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
                self._wait(0.6)
                continue
            self.sort_class = cls
            self.last_sort = {"ok": True, "class_id": cls, "label": SORT_LABELS[cls],
                              "error": None, "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            log("自动分拣：识别到 %s，开始抓取" % cls)
            self._pick_and_place(cls)
            self.auto_cycles += 1
            self._move(P_IDENTIFY, 900)    # 回到识别站位，继续下一轮
            self._wait(0.5)
        log("自动分拣模式已关闭")

    def act_white_view(self):
        self.last_error = None
        WHITE.check(self)
        vision_start()
        deadline = time.monotonic() + 8
        first = None
        while time.monotonic() < deadline:
            WHITE.check(self)
            health = _vision_health() or {}
            seq = health.get("frame_count")
            if health.get("status") == "READY" and isinstance(seq, int) and seq > 0:
                if first is not None and seq > first:
                    WHITE.run(self, "white_view")
                    return
                first = seq
            self._wait(.1)
        raise ValueError("相机未连续出帧，取消回位")

    def act_white_stack(self):
        WHITE.run(self, "white_stack")

    def act_white_red_once(self):
        WHITE.run(self, "white_red_once")

    def act_white_once(self):
        WHITE.run(self, "white_once")

    def act_white_gesture(self):
        # The gesture is consumed once. Do not re-arm it after stop or failure.
        with _CAM_LOCK:
            GCONTROL.stop()
            voice = globals().get("VCONTROL")
            if voice is not None:
                voice.stop()
            if WHITE is None:
                raise ValueError("白区分拣模型不可用")
            WHITE.run(self, "white_gesture")

    def act_white_auto(self):
        WHITE.run(self, "white_auto")

    def act_sort_any(self):
        if WHITE is not None:
            return self.act_white_once()
        return self.act_sort_legacy()

    def act_sort_legacy(self):
        """任意位置分拣：YOLO 识别类别+像素坐标 -> 透视标定映射到机械臂坐标 -> 逆解抓取 -> 投筐。"""
        try:
            import numpy as np
            import sort_ik
        except Exception as exc:
            log("任意位置分拣依赖加载失败: %s" % exc)
            return
        try:
            with open(CALIB_PATH, "r", encoding="utf-8") as f:
                calib = json.load(f)
            H = np.array(calib["H"], dtype=float)
            rpy = calib["rpy"]
            z_pick = float(calib.get("z_pick", 0.10))
            z_surface = calib.get("z_surface")      # [a, bx, cy, dyy]：指尖触到顶面时的高度曲面
            grip_depth = float(calib.get("grip_depth", 0.016))
        except Exception as exc:
            log("读取标定文件失败: %s" % exc)
            return
        _ensure_frame_source()             # 检测器需要能取到帧，幂等准备
        self._clamp(False)
        self._move(P_ANY_INSPECT, 1200)    # 移到标定用俯视姿态
        self._wait(0.35)
        votes = {}
        pos = {}
        last_frame = None
        deadline = time.time() + 5.0
        while time.time() < deadline:
            if self._stop.is_set():
                raise StopRequested()
            det = yolo_latest()
            if det is not None and det["frame_id"] != last_frame:
                last_frame = det["frame_id"]
                cls = det["class_id"]
                votes[cls] = votes.get(cls, 0) + 1
                pos[cls] = yolo_center_in_calib(det)
                if votes[cls] >= SORT_CONFIRM_FRAMES:
                    break
            time.sleep(0.1)
        if not votes:
            age = yolo_last_seen_age()
            if age is None:
                log("任意位置分拣：未收到任何检测回调，取消（请确认检测器在运行并回调 5005）")
            else:
                log("任意位置分拣：收到检测但无有效积木（最近一次 %.1fs 前），取消" % age)
            self._move(P_HOME, 700)
            return
        cls = max(votes, key=votes.get)
        u, v = pos[cls]
        q = H @ np.array([u, v, 1.0])
        x, y = q[0] / q[2], q[1] / q[2]
        if not in_grab_area(x, y):
            log("任意位置分拣：%s 映射到 (%.3f,%.3f)，超出可抓取区域，取消（请把积木放白框靠内一侧）"
                % (cls, x, y))
            self._move(P_HOME, 700)
            return
        if z_surface:
            # 标定得到的顶面高度曲面，再往下 16mm 让两指夹住积木侧面
            a, bx, cy, dyy = [float(t) for t in z_surface]
            z_pick = a + bx * x + cy * y + dyy * y * y - grip_depth
        else:
            z_pick = min(0.105, max(Z_PICK_MIN, z_pick + Z_PICK_SLOPE * (y - Z_PICK_REF)))
        pick = sort_ik.ik(x, y, z_pick, rpy)
        log("任意位置分拣：%s 像素(%.0f,%.0f) -> (%.3f,%.3f) z=%.3f 逆解 %s" %
            (cls, u, v, x, y, z_pick, [round(t, 1) for t in pick] if pick else None))
        if not sort_ik.pose_ok(pick):
            log("任意位置分拣：目标超出可达范围，取消")
            self._move(P_HOME, 700)
            return
        self.sort_class = cls
        self._move(P_PICK_TOP, 750)
        self._move([int(round(t)) for t in pick], 650)
        self._clamp(True)
        self._wait(0.25)
        self._move(P_PICK_TOP, 750)
        bin_pose = list(ANY_BINS[cls])
        bin_pose[4] = int(round(pick[4]))     # 夹爪旋转跟随抓取位，避免搬运途中把积木拧转 180°
        self._move(bin_pose, 900)
        self._clamp(False)
        self._wait(0.4)
        lift = list(bin_pose)
        lift[1] = P_PICK_TOP[1]
        lift[2] = P_PICK_TOP[2]
        lift[3] = P_PICK_TOP[3]
        self._move(lift, 500)
        self._wait(0.15)
        self._move(P_HOME, 700)

    def start(self, name):
        if name not in self.ACTIONS:
            raise KeyError(name)
        with self._lock:
            if self.busy:
                return False
            self.busy = True
            self.current = name
            self._stop.clear()
        label, method, _ = self.ACTIONS[name]
        threading.Thread(target=self._run, args=(label, method), daemon=True).start()
        return True

    def _run(self, label, method):
        log("开始动作 %s" % label)
        try:
            getattr(self, method)()
            log("动作完成 %s" % label)
        except StopRequested:
            log("动作被停止 %s" % label)
            if self.current in WHITE_ACTIONS:
                return
            try:
                self.act_home()
            except Exception:
                pass
        except Exception as exc:
            self.last_error = "%s: %s" % (type(exc).__name__, exc)
            log("动作失败 %s -> %s" % (label, self.last_error))
            log(traceback.format_exc())
        finally:
            with self._lock:
                self.busy = False
                self.current = None

    def stop(self):
        self._stop.set()
        log("收到停止指令")

    def state(self):
        return {
            "status": "READY" if not self.busy else "BUSY",
            "busy": self.busy,
            "action": self.current,
            "last_error": self.last_error,
            "last_sort": self.last_sort,
            "auto_cycles": self.auto_cycles,
            "dry_run": DRY_RUN,
            "actions": [{"name": k, "label": v[0], "duration_ms": v[2] * 1000}
                        for k, v in self.ACTIONS.items() if k not in HIDDEN_ACTIONS],
        }


CTRL = ArmController()
WHITE = None
WHITE_ACTIONS = {"white_once", "white_stack", "white_red_once", "white_auto", "white_view", "sort_any", "white_gesture"}
GESTURE = None
_gesture_init = threading.Lock()


def gesture_worker():
    """懒加载：只有真正开启手势识别时才导入 cv2/mediapipe。"""
    global GESTURE
    with _gesture_init:
        if GESTURE is None:
            from gesture_service import GestureWorker
            GESTURE = GestureWorker()
    return GESTURE


def release_gesture_camera():
    # stop() only sets an event. The worker closes VideoCapture in finally.
    if GESTURE is None:
        return
    GESTURE.stop()
    deadline = time.monotonic() + 6
    while GESTURE.is_running():
        if time.monotonic() >= deadline:
            raise RuntimeError("手势摄像头未能释放，取消切换")
        time.sleep(.05)


# ---------- 视觉：摄像头帧服务（复用 src/vision/camera_frame_server.py）----------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VISION_DIR = os.path.normpath(os.path.join(BASE_DIR, "..", "vision"))
VISION_PORT = 5010
_vision_proc = None
_vision_lock = threading.Lock()
_CAM_LOCK = threading.Lock()


def _vision_health():
    """探测 5010 上是否已有可用的帧服务（含上一个 agent 实例遗留的进程）。"""
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/health" % VISION_PORT, timeout=1.5) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception:
        return None


def vision_start():
    global _vision_proc
    with _vision_lock:
        if GESTURE is not None and GESTURE.is_running():
            raise RuntimeError("手势摄像头尚未释放")
        if _vision_proc is not None and _vision_proc.poll() is None:
            return False
        if _vision_health() is not None:
            log("复用已在运行的视觉帧服务 port=%d" % VISION_PORT)
            return True
        script = os.path.join(VISION_DIR, "camera_frame_server.py")
        if not os.path.exists(script):
            raise FileNotFoundError(script)
        _vision_proc = subprocess.Popen(
            [sys.executable, script, "--port", str(VISION_PORT)],
            cwd=VISION_DIR, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    log("视觉帧服务启动 port=%d" % VISION_PORT)
    return True


def vision_stop():
    global _vision_proc
    with _vision_lock:
        proc, _vision_proc = _vision_proc, None
    stopped = False
    if proc is not None and proc.poll() is None:
        proc.terminate()
        try:
            proc.wait(3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=2)
        stopped = True
    # Never kill an unrelated process just because it owns a port.
    if _vision_health() is not None:
        raise RuntimeError("分拣摄像头仍由其他帧服务占用，请先关闭该服务")
    if stopped:
        log("视觉帧服务已停止")
    return stopped


def vision_running():
    if _vision_proc is not None and _vision_proc.poll() is None:
        return True
    return _vision_health() is not None


def vision_status():
    result = {"running": vision_running(), "port": VISION_PORT,
              "camera": "unknown", "error": None}
    if result["running"]:
        health = _vision_health()
        if health is None:
            result["error"] = "帧服务无响应"
        else:
            result["camera"] = health.get("status")
            result["error"] = health.get("error")
    if WHITE is not None:
        result["white"] = WHITE.status(result["running"] and result["camera"] == "READY")
    return result


def vision_frame():
    if not vision_running():
        return None
    try:
        with urllib.request.urlopen(
                "http://127.0.0.1:%d/frame" % VISION_PORT, timeout=3) as resp:
            return resp.read()
    except Exception:
        return None


def _delayed_vision_start(delay=1.8):
    """等机械臂下探到识别姿态后再开摄像头，避免拍到运动画面。"""
    time.sleep(delay)
    try:
        vision_start()
    except Exception as exc:
        log("视觉帧服务启动失败: %s" % exc)


def _ensure_frame_source():
    """保证检测器有帧可取、且检测结果有地方可回调；三个分拣动作开头都会调用。"""
    start_vision_receiver()   # 幂等：notebook 模式下自动补齐 5005 接收端
    age = yolo_last_seen_age()
    log("识别链路：5005 接收端 %s，最近一次检测回调 %s" % (
        "在监听" if _receiver_server is not None else "未在本进程监听",
        "无" if age is None else "%.1fs 前" % age))
    if GESTURE is not None and GESTURE.status_dict().get("running"):
        log("手势识别运行中：检测器 --frame-url 请用 http://<板子>:5005/gesture/frame")
        return
    if _vision_health() is not None:
        return
    try:
        vision_start()
    except Exception as exc:
        log("视觉帧服务启动失败: %s" % exc)
        return
    deadline = time.time() + 3.0
    while time.time() < deadline:
        health = _vision_health()
        if health is not None:
            # 刚启动时首帧还没出来也报 DEGRADED，只有真有 error 才是摄像头打不开
            if health.get("status") != "READY" and health.get("error"):
                log("5010 帧服务异常：%s（/dev/video0 很可能被手势识别等进程占用）"
                    % health.get("error"))
            return
        time.sleep(0.3)
    log("5010 帧服务未就绪：检测器拉不到画面，请检查 /dev/video0 是否被占用")


# 手势 → 动作映射（与 gesture_to_action.ipynb 保持一致）
GESTURE_ACTION_MAP = {
    "FIST": "clamp_close",
    "OPEN_PALM": "clamp_open",
    "POINT_UP": "home",
    "PEACE": "white_gesture",
    "ROCK": "dance",
    "PINCH": "fold",
    "THUMBS_UP": "wave",
}
GESTURE_LABELS = {
    "FIST": "握拳",
    "OPEN_PALM": "张开手掌",
    "POINT_UP": "食指向上",
    "PEACE": "剪刀手",
    "ROCK": "摇滚",
    "PINCH": "捏合",
    "THUMBS_UP": "点赞",
}
CONTROL_COOLDOWN_S = 3.0
CONTROL_MIN_CONF = 0.6


class GestureControl:
    """把手势识别结果转成机械臂动作：同一手势冷却、机械臂忙时跳过。"""

    def __init__(self, controller):
        self.ctrl = controller
        self.enabled = False
        self.count = 0
        self.last = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._last_entry = None
        self._last_trigger = {}

    def start(self):
        with self._lock:
            if self.enabled:
                return False
            history = ((GESTURE.status_dict().get("gesture") or {}).get("history")
                       if GESTURE is not None else None)
            self._last_entry = ((history[-1].get("at"), history[-1].get("gesture_id"))
                                if history else None)
            self.enabled = True
            stop = self._stop = threading.Event()
        threading.Thread(target=self._loop, args=(stop,), daemon=True).start()
        log("手势控制已开启")
        return True

    def stop(self):
        with self._lock:
            if not self.enabled:
                return False
            self.enabled = False
            self._stop.set()
        log("手势控制已关闭")
        return True

    def _loop(self, stop):
        while not stop.is_set():
            try:
                self._tick(stop)
            except Exception as exc:
                log("手势控制循环异常: %s" % exc)
            stop.wait(.05)

    def _tick(self, stop=None):
        if not _CAM_LOCK.acquire(False):
            return
        try:
            with self._lock:
                if self.enabled and (stop is None or stop is self._stop):
                    self._dispatch()
        finally:
            _CAM_LOCK.release()

    def _dispatch(self):
        if GESTURE is None:
            return
        gesture = (GESTURE.status_dict().get("gesture") or {})
        history = gesture.get("history") or []
        if not history:
            return
        entry = history[-1]
        key = (entry.get("at"), entry.get("gesture_id"))
        if key == self._last_entry:
            return
        self._last_entry = key
        gid = entry.get("gesture_id")
        conf = float(entry.get("confidence") or 0)
        action = GESTURE_ACTION_MAP.get(gid)
        if not action:
            return
        if not CONTROL_MIN_CONF <= conf <= 1:
            log("手势 %s 置信度 %.2f 低于门限，忽略" % (gid, conf))
            return
        now = time.time()
        if now - self._last_trigger.get(gid, 0) < CONTROL_COOLDOWN_S:
            log("手势 %s 冷却中，忽略" % gid)
            return
        if self.ctrl.busy:
            log("机械臂忙（%s），忽略手势 %s" % (self.ctrl.current, gid))
            return
        self._last_trigger[gid] = now
        if self.ctrl.start(action):
            self.count += 1
            self.last = {
                "gesture_id": gid,
                "gesture_label": GESTURE_LABELS.get(gid, gid),
                "action": action,
                "action_label": self.ctrl.ACTIONS[action][0],
                "confidence": round(conf, 3),
                "at": time.strftime("%Y-%m-%dT%H:%M:%S"),
            }
            log("手势 %s(%.2f) -> 执行 %s" % (gid, conf, action))

    def status(self):
        mapping = [
            {
                "gesture_id": gid,
                "gesture_label": GESTURE_LABELS[gid],
                "action": action,
                "action_label": self.ctrl.ACTIONS[action][0],
            }
            for gid, action in GESTURE_ACTION_MAP.items()
        ]
        return {
            "enabled": self.enabled,
            "count": self.count,
            "min_confidence": CONTROL_MIN_CONF,
            "cooldown_s": CONTROL_COOLDOWN_S,
            "last": self.last,
            "mapping": mapping,
        }


GCONTROL = GestureControl(CTRL)


def gesture_status():
    status = gesture_worker().status_dict()
    status["control"] = GCONTROL.status()
    status["sort_active"] = CTRL.current == "white_gesture"
    status["white_busy"] = CTRL.current in WHITE_ACTIONS
    return status


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _send(self, code, body):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        pass

    def _send_jpeg(self, data):
        self.send_response(200)
        self.send_header("Content-Type", "image/jpeg")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/")
        if path in ("/health", ""):
            self._send(200, {"status": "READY", "dry_run": DRY_RUN})
        elif path == "/sort-feed":
            import sys
            from urllib.parse import parse_qs
            if __package__:
                from .sort_feed import feed
            else:
                from sort_feed import feed
            offset = parse_qs(self.path.partition("?")[2]).get("after", ["0"])[0]
            self._send(200, feed(sys.modules[__name__], int(offset)))
        elif path == "/state":
            self._send(200, CTRL.state())
        elif path == "/actions":
            self._send(200, {"actions": CTRL.state()["actions"]})
        elif path == "/gesture/status":
            self._send(200, gesture_status())
        elif path == "/gesture/latest":
            status = gesture_worker().status_dict()
            self._send(200, {
                "sort_active": CTRL.current == "white_gesture",
                "status": status["status"],
                "running": status["running"],
                "error": status["error"],
                "fps": status["fps"],
                "gesture": status["gesture"],
            })
        elif path == "/gesture/frame":
            data, seq = gesture_worker().snapshot()
            if not data:
                self._send(404, {"error": "frame not ready", "status": gesture_worker().status})
            else:
                self._send_jpeg(data)
        elif path == "/vision/status":
            self._send(200, vision_status())
        elif path == "/vision/latest":
            self._send(200, {"detection": yolo_latest()})
        elif path == "/vision/frame":
            data = vision_frame()
            if data:
                self._send_jpeg(data)
            else:
                self._send(404, {"error": "vision frame not ready",
                                 "vision": vision_status()})
        else:
            self._send(404, {"error": "not found", "path": path})

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            body = {}
        switching = path in ("/gesture/control/start", "/voice/control/start",
                             "/gesture/start", "/vision/stop", "/vision/start", "/pose")
        if switching and not _CAM_LOCK.acquire(False):
            self._send(409, {"error": "camera busy", "action": CTRL.current})
            return
        try:
            if switching and CTRL.current in WHITE_ACTIONS:
                self._send(409, {"error": "busy", "action": CTRL.current})
                return
            if path == "/gesture/start":
                vision_stop()
                started = gesture_worker().start()
                self._send(202 if started else 409,
                           {"status": "STARTING" if started else "ALREADY_RUNNING"})
                return
            if path == "/gesture/stop":
                GCONTROL.stop()
                if CTRL.current == "white_gesture":
                    CTRL.stop()
                gesture_worker().stop()
                self._send(202, {"status": "STOPPING", "control_enabled": GCONTROL.enabled})
                return
            if path == "/gesture/control/start":
                vision_stop()
                worker = gesture_worker()
                worker.start()
                started = GCONTROL.start()
                self._send(202, {
                    "status": "STARTED" if started else "ALREADY_ENABLED",
                    "recognition": worker.status_dict().get("status"),
                    "control": GCONTROL.status(),
                })
                return
            if path == "/gesture/control/stop":
                GCONTROL.stop()
                if CTRL.current == "white_gesture":
                    CTRL.stop()
                self._send(202, {"status": "STOPPED", "control": GCONTROL.status()})
                return
            if path == "/vision/start":
                GCONTROL.stop()
                release_gesture_camera()
                if WHITE is not None:
                    if not CTRL.start("white_view"):
                        self._send(409, {"error": "busy", "action": CTRL.current})
                        return
                    self._send(202, {"status": "STARTED", "inspect": False, "vision": vision_status()})
                    return
                if CTRL.start("inspect"):
                    threading.Thread(target=_delayed_vision_start, daemon=True).start()
                    self._send(202, {"status": "INSPECTING",
                                     "inspect": True,
                                     "pose": P_INSPECT,
                                     "vision": vision_status()})
                else:
                    started = vision_start()
                    self._send(202 if started else 409,
                               {"status": "STARTED" if started else "ALREADY_RUNNING",
                                "inspect": False,
                                "vision": vision_status()})
                return
            if path == "/vision/stop":
                vision_stop()
                self._send(202, {"status": "STOPPED", "vision": vision_status()})
                return
            if path == "/vision/detection":
                # 本地 YOLO 检测器回调：缓存最新一帧识别结果，分拣时读缓存
                if not yolo_ingest(body):
                    self._send(400, {"error": "需要 detections 数组"})
                    return
                self._send(200, {"ok": True,
                                 "count": len(body.get("detections") or [])})
                return
            if path == "/pose":
                pose = body.get("pose")
                if not isinstance(pose, list) or len(pose) not in (5, 6):
                    self._send(400, {"error": "pose 需要 5 或 6 个整数"})
                    return
                try:
                    vals = [int(v) for v in pose]
                except Exception:
                    self._send(400, {"error": "pose 必须是整数"})
                    return
                if CTRL.busy:
                    self._send(409, {"error": "busy", "action": CTRL.current})
                    return
                CTRL._stop.clear()  # 手动指定姿态视为新动作，清掉上一次的停止标志
                duration = int(body.get("duration_ms", 1200))
                if len(vals) == 6:
                    CTRL._write6(vals, duration)
                else:
                    CTRL._move(vals, duration)
                self._send(200, {"status": "MOVED", "pose": vals})
                return
            if path.startswith("/sort/"):
                cls = path[len("/sort/"):]
                if cls not in P_BINS:
                    self._send(404, {"error": "unknown class", "class_id": cls})
                    return
                CTRL.sort_class = cls
                if not CTRL.start("sort"):
                    self._send(409, {"error": "busy", "action": CTRL.current})
                    return
                self._send(202, {"status": "ACCEPTED", "class_id": cls,
                                 "label": SORT_LABELS[cls], "bin_pose": P_BINS[cls]})
                return
            if path == "/stop":
                GCONTROL.stop()
                was_busy = CTRL.busy
                CTRL.stop()
                if not was_busy and WHITE is None:
                    # 空闲时也归位，保证「停止」按钮始终有可见反馈
                    CTRL.start("home")
                self._send(202, {"status": "STOPPING" if was_busy else ("IDLE" if WHITE else "HOMING"),
                                 "busy": was_busy})
                return
            if path.startswith("/actions/"):
                name = path[len("/actions/"):]
                if name.startswith("grip_"):
                    from white_sort.grip_check import answer_grip
                    if answer_grip(CTRL, name):
                        self._send(202, {"status": "ACCEPTED"})
                    else:
                        self._send(409, {"error": "grip confirmation expired"})
                    return
                if name == "white_gesture":
                    self._send(403, {"error": "请通过手势控制触发剪刀手"})
                    return
                if name.startswith("white_") and WHITE is None:
                    self._send(503, {"error": "white_sort model unavailable"})
                    return
                if name not in CTRL.ACTIONS:
                    self._send(404, {"error": "unknown action", "action": name})
                    return
                if not CTRL.start(name):
                    self._send(409, {"error": "busy", "action": CTRL.current})
                    return
                self._send(202, {"status": "ACCEPTED", "action": name})
                return
            self._send(404, {"error": "not found", "path": path})
        except Exception as exc:
            self._send(500, {"error": "%s: %s" % (type(exc).__name__, exc)})
        finally:
            if switching:
                _CAM_LOCK.release()


class VisionReceiverHandler(BaseHTTPRequestHandler):
    """只接收识别结果的极简 HTTP 服务。

    notebook 模式不会运行 robot_agent.py 的完整服务，而本地检测器需要一个回调地址，
    这个接收端只处理 /vision/detection（写入缓存）与 /vision/latest（调试），
    不提供任何动作接口，避免出现第二个 ArmController 同时驱动舵机。
    """

    protocol_version = "HTTP/1.1"

    def _send(self, code, body):
        data = json.dumps(body, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, fmt, *args):
        pass

    def do_GET(self):
        path = self.path.split("?")[0].rstrip("/")
        if path in ("/health", ""):
            self._send(200, {"status": "READY", "mode": "vision-receiver"})
        elif path == "/vision/latest":
            self._send(200, {"detection": yolo_latest()})
        else:
            self._send(404, {"error": "not found", "path": path})

    def do_POST(self):
        path = self.path.split("?")[0].rstrip("/")
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            body = {}
        if path != "/vision/detection":
            self._send(404, {"error": "not found", "path": path})
            return
        if not yolo_ingest(body):
            self._send(400, {"error": "需要 detections 数组"})
            return
        self._send(200, {"ok": True, "count": len(body.get("detections") or [])})


_receiver_server = None
_receiver_lock = threading.Lock()


def start_vision_receiver(port=None):
    """在本进程开一个识别结果接收端（notebook 模式用），重复调用安全。"""
    global _receiver_server
    port = PORT if port is None else port
    with _receiver_lock:
        if _receiver_server is not None:
            return False
        try:
            server = ThreadingHTTPServer(("0.0.0.0", port), VisionReceiverHandler)
        except OSError as exc:
            # 端口已被占用：若已有服务在监听（如 python3 robot_agent.py），直接复用
            try:
                with urllib.request.urlopen(
                        "http://127.0.0.1:%d/health" % port, timeout=1.0):
                    log("5005 已有服务在监听，直接复用")
                    return False
            except Exception:
                log("识别接收端未能监听 port=%d：%s" % (port, exc))
                return False
        _receiver_server = server
    threading.Thread(target=server.serve_forever, daemon=True).start()
    log("识别结果接收端已启动 port=%d，等待检测器回调 /vision/detection" % port)
    return True


if __name__ == "__main__":
    if os.path.isfile(os.path.join(BASE_DIR,"models","block-full-v4-corners-best.onnx")):
        from white_sort import Workspace
        WHITE = Workspace(sys.modules[__name__])
        WHITE.preload()
    log("robot_agent 启动 port=%d dry_run=%s" % (PORT, DRY_RUN))
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()


