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
P_BINS = {
    "recyclable": [48, 48, 50, 8, 270],     # 蓝 -> p_Blue（手掰标定+底座微调至48，防磕主体框）
    "hazardous":  [114, 22, 66, 56, 270],    # 红 -> p_Red
    "kitchen":    [131, 50, 45, 10, 270],    # 绿 -> p_Green（手掰标定，防磕主体框）
    "other":      [66, 23, 63, 56, 270],     # 黄 -> p_Yellow（底座66 + 高度降5°至s3=63，防磕/防弹）
}


# 任意位置分拣专用投放姿态（与固定分拣 P_BINS 完全分开，单独标定）
# 蓝/绿在旧姿态会碰桌面/主体框，抬高 8°；黄/红保持原高度
ANY_BINS = {
    "recyclable": [34, 61, 32, 25, 90],      # 蓝图标（示教）
    "kitchen":    [138, 57, 34, 29, 90],     # 绿图标（示教）
    "hazardous":  [51, 40, 35, 59, 90],      # 红图标（示教，抬高版）
    "other":      [127, 32, 45, 59, 90],     # 灰图标/其他垃圾（示教，抬高版）
}

# 颜色 -> 垃圾类别 映射（按台面垃圾桶实际摆放修改）
COLOR_TO_CLASS = {
    "blue":   "recyclable",
    "red":    "hazardous",
    "green":  "kitchen",
    "yellow": "other",
}
# HSV 颜色阈值（沿用课程 Color_follow，现场光照不同可微调）
COLOR_HSV = {
    "red":    [((0,   90,  90), (10,  255, 255)),
               ((170, 90,  90), (180, 255, 255))],
    "green":  [((50,  60,  40), (80,  255, 255))],
    "blue":   [((100, 90,  90), (130, 255, 255))],
    "yellow": [((20,  90,  90), (45,  255, 255))],
}
# 任意位置识别用的阈值：放宽饱和度/亮度下限，适应桌面不同位置的阴影
ANY_COLOR_HSV = {
    "red":    [((0,   90,  50), (10,  255, 255)),
               ((170, 90,  50), (180, 255, 255))],
    "green":  [((45,  60,  40), (85,  255, 255))],
    "blue":   [((95, 100,  50), (135, 255, 255))],
    "yellow": [((18,  80,  60), (45,  255, 255))],
}
ANY_MIN_AREA_RATIO = 0.008         # 全画面识别的最小面积（占画面比例）
# 抓取高度随 y 的经验补偿：y≈0.18 时用 0.10；y≈0.157 时实测需降到 0.085。
# 拟合斜率 0.65，前侧最低 0.082，标定区仍用 0.10。
Z_PICK_REF = 0.18
Z_PICK_SLOPE = 0.65
Z_PICK_MIN = 0.085
# 像素 -> 机械臂坐标的标定文件（四点透视变换，见 _calib/sort_calib.json）
CALIB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                          "_calib", "sort_calib.json")
SORT_MIN_AREA = 600                # 目标最小面积（像素²）
SORT_CONFIRM_FRAMES = 3            # 分拣时连续多少帧同色才确认
SORT_ROI = (0.30, 0.75, 0.75, 1.00)  # 取件点 ROI（x1,y1,x2,y2 比例）：识别站位下积木在画面底部中央
SORT_LABELS = {
    "recyclable": "可回收物",
    "hazardous": "有害垃圾",
    "kitchen": "厨余垃圾",
    "other": "其他垃圾",
}
HIDDEN_ACTIONS = {"auto_sort"}  # 自动分拣模式由「垃圾分拣」页开关控制，不在通用动作清单展示

# 摄像头帧提供者：外部（notebook/HTTP 手势 worker）注册 callable() -> BGR帧 或 None。
# act_sort 优先用它拿帧做颜色识别，避免与手势识别抢 /dev/video0；
# 未注册时 act_sort 会自己尝试开摄像头（此时需确保无其他进程占用）。
CAMERA_FRAME_PROVIDER = None


def detect_color_in_frame(frame):
    """在画面中央 ROI 内找面积最大的彩色目标。返回 (color_name or None, max_area)。"""
    import cv2
    import numpy as np
    h, w = frame.shape[:2]
    x1, y1, x2, y2 = SORT_ROI
    roi = frame[int(h * y1):int(h * y2), int(w * x1):int(w * x2)]
    if roi.size == 0:
        return None, 0
    hsv = cv2.cvtColor(roi, cv2.COLOR_BGR2HSV)
    best_color, best_area = None, 0
    for color, ranges in COLOR_HSV.items():
        mask = None
        for lo, hi in ranges:
            m = cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8))
            mask = m if mask is None else cv2.bitwise_or(mask, m)
        mask = cv2.erode(mask, None, iterations=2)
        mask = cv2.dilate(mask, None, iterations=2)
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        if cnts:
            c = max(cnts, key=cv2.contourArea)
            area = cv2.contourArea(c)
            if area > best_area:
                best_color, best_area = color, area
    if best_area >= SORT_MIN_AREA:
        return best_color, best_area
    return None, 0


def detect_color_pos_in_frame(frame):
    """全画面检测面积最大的彩色积木，返回 (color, u, v, area)，坐标为原图像素。"""
    import cv2
    import numpy as np
    h, w = frame.shape[:2]
    hsv = cv2.cvtColor(frame, cv2.COLOR_BGR2HSV)
    min_area = h * w * ANY_MIN_AREA_RATIO
    best = None
    for color, ranges in ANY_COLOR_HSV.items():
        mask = None
        for lo, hi in ranges:
            m = cv2.inRange(hsv, np.array(lo, np.uint8), np.array(hi, np.uint8))
            mask = m if mask is None else cv2.bitwise_or(mask, m)
        mask = cv2.erode(mask, None, iterations=2)
        mask = cv2.dilate(mask, None, iterations=2)
        cnts, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for c in cnts:
            area = cv2.contourArea(c)
            if area < min_area:
                continue
            mm = cv2.moments(c)
            if mm["m00"] == 0:
                continue
            u = mm["m10"] / mm["m00"]
            v = mm["m01"] / mm["m00"]
            if best is None or area > best[3]:
                best = (color, u, v, area)
    return best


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

    ACTIONS = {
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
    }

    # ---------- 调度 ----------
    def _grab_frame_once(self):
        """拿一帧用于颜色识别：5010 帧服务在跑就复用它，否则自己开摄像头。"""
        if vision_running():
            data = vision_frame()
            if data:
                import cv2
                import numpy as np
                frame = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
                if frame is not None:
                    return frame
        import cv2
        cap = cv2.VideoCapture(0)
        if not cap.isOpened():
            return None
        try:
            for _ in range(5):
                if self._stop.is_set():
                    raise StopRequested()
                ok, f = cap.read()
                if ok and f is not None:
                    return f
                time.sleep(0.1)
            return None
        finally:
            cap.release()

    def _detect_sort_class(self, deadline_s=4.0):
        """拍多帧识别积木颜色，投票确认后返回垃圾类别；失败返回 None。"""
        votes = {}
        deadline = time.time() + deadline_s
        while time.time() < deadline:
            if self._stop.is_set():
                raise StopRequested()
            if CAMERA_FRAME_PROVIDER is not None:
                try:
                    frame = CAMERA_FRAME_PROVIDER()
                except Exception as e:
                    log("frame provider 异常: %s" % e)
                    frame = None
            else:
                frame = self._grab_frame_once()
            if frame is None:
                time.sleep(0.1)
                continue
            color, area = detect_color_in_frame(frame)
            if color is not None:
                votes[color] = votes.get(color, 0) + 1
                if votes[color] >= SORT_CONFIRM_FRAMES:
                    cls = COLOR_TO_CLASS.get(color)
                    log("识别颜色 %s (area=%d) -> 类别 %s" % (color, area, cls))
                    return cls
            time.sleep(0.05)
        if votes:
            color = max(votes, key=votes.get)
            cls = COLOR_TO_CLASS.get(color)
            log("颜色识别(投票) %s -> %s" % (color, cls))
            return cls
        log("颜色识别失败：ROI 内未找到达标色块")
        return None

    def act_sort(self):
        """颜色识别分拣（眼在手上）：识别站位识别颜色 -> 取件 -> 投放到对应料筐 -> 归位。"""
        self._clamp(False)                 # 张开
        self._move(P_IDENTIFY, 900)        # 移到识别站位：摄像头俯视桌面取件点
        self._wait(0.25)                   # 等云台稳定（缩短）
        cls = self._detect_sort_class()    # 在识别站位识别积木颜色
        if cls is None or cls not in P_BINS:
            self.last_sort = {"ok": False, "class_id": None, "label": None,
                              "error": "未识别到积木颜色（请把积木放到取件点）",
                              "at": time.strftime("%Y-%m-%dT%H:%M:%S")}
            log("未识别到积木颜色，取消本次分拣（请把积木放到取件点）")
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

    def act_sort_any(self):
        """任意位置分拣：俯视识别颜色+像素坐标 -> 透视标定映射到机械臂坐标 -> 逆解抓取 -> 投筐。"""
        try:
            import cv2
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
        except Exception as exc:
            log("读取标定文件失败: %s" % exc)
            return
        self._clamp(False)
        self._move(P_ANY_INSPECT, 1200)    # 移到标定用俯视姿态
        self._wait(0.35)
        votes = {}
        pos = {}
        deadline = time.time() + 5.0
        while time.time() < deadline:
            if self._stop.is_set():
                raise StopRequested()
            if CAMERA_FRAME_PROVIDER is not None:
                try:
                    frame = CAMERA_FRAME_PROVIDER()
                except Exception as exc:
                    log("frame provider 异常: %s" % exc)
                    frame = None
            else:
                frame = self._grab_frame_once()
            if frame is not None:
                det = detect_color_pos_in_frame(frame)
                if det is not None:
                    color, u, v, area = det
                    h, w = frame.shape[:2]
                    # 标定是在 640x480 下做的，统一缩放回去
                    u = u * 640.0 / w
                    v = v * 480.0 / h
                    votes[color] = votes.get(color, 0) + 1
                    pos[color] = (u, v)
                    if votes[color] >= SORT_CONFIRM_FRAMES:
                        break
            time.sleep(0.05)
        if not votes:
            log("任意位置分拣：未识别到积木，取消（请把积木放到摄像头视野内）")
            self._move(P_HOME, 700)
            return
        color = max(votes, key=votes.get)
        cls = COLOR_TO_CLASS.get(color)
        if cls is None or cls not in P_BINS:
            log("任意位置分拣：颜色 %s 无对应筐，取消" % color)
            self._move(P_HOME, 700)
            return
        u, v = pos[color]
        q = H @ np.array([u, v, 1.0])
        x, y = q[0] / q[2], q[1] / q[2]
        z_pick = min(0.105, max(Z_PICK_MIN, z_pick + Z_PICK_SLOPE * (y - Z_PICK_REF)))
        pick = sort_ik.ik(x, y, z_pick, rpy)
        log("任意位置分拣：%s 像素(%.0f,%.0f) -> (%.3f,%.3f) z=%.3f 逆解 %s" %
            (color, u, v, x, y, z_pick, [round(t, 1) for t in pick] if pick else None))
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
        bin_pose = ANY_BINS[cls]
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
GESTURE = None


def gesture_worker():
    """懒加载：只有真正开启手势识别时才导入 cv2/mediapipe。"""
    global GESTURE
    if GESTURE is None:
        from gesture_service import GestureWorker
        GESTURE = GestureWorker()
    return GESTURE


# ---------- 视觉：摄像头帧服务（复用 src/vision/camera_frame_server.py）----------
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
VISION_DIR = os.path.normpath(os.path.join(BASE_DIR, "..", "vision"))
VISION_PORT = 5010
_vision_proc = None
_vision_lock = threading.Lock()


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
        except Exception:
            proc.kill()
        stopped = True
    # 兜底：清理上一个 agent 实例遗留、当前拿不到句柄的帧服务
    if _vision_health() is not None:
        subprocess.call(["fuser", "-k", "%d/tcp" % VISION_PORT],
                        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        time.sleep(0.5)
        stopped = True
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


# 手势 → 动作映射（与 gesture_to_action.ipynb 保持一致）
GESTURE_ACTION_MAP = {
    "FIST": "clamp_close",
    "OPEN_PALM": "clamp_open",
    "POINT_UP": "home",
    "PEACE": "sort",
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
            self.enabled = True
            self._last_entry = None
        self._stop.clear()
        threading.Thread(target=self._loop, daemon=True).start()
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

    def _loop(self):
        while not self._stop.is_set():
            try:
                self._tick()
            except Exception as exc:
                log("手势控制循环异常: %s" % exc)
            time.sleep(0.2)

    def _tick(self):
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
        if conf < CONTROL_MIN_CONF:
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
        elif path == "/state":
            self._send(200, CTRL.state())
        elif path == "/actions":
            self._send(200, {"actions": CTRL.state()["actions"]})
        elif path == "/gesture/status":
            self._send(200, gesture_status())
        elif path == "/gesture/latest":
            status = gesture_worker().status_dict()
            self._send(200, {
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
        try:
            if path == "/gesture/start":
                vision_stop()
                started = gesture_worker().start()
                self._send(202 if started else 409,
                           {"status": "STARTING" if started else "ALREADY_RUNNING"})
                return
            if path == "/gesture/stop":
                GCONTROL.stop()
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
                self._send(202, {"status": "STOPPED", "control": GCONTROL.status()})
                return
            if path == "/vision/start":
                GCONTROL.stop()
                if GESTURE is not None:
                    GESTURE.stop()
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
                if not was_busy:
                    # 空闲时也归位，保证「停止」按钮始终有可见反馈
                    CTRL.start("home")
                self._send(202, {"status": "STOPPING" if was_busy else "HOMING",
                                 "busy": was_busy})
                return
            if path.startswith("/actions/"):
                name = path[len("/actions/"):]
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


if __name__ == "__main__":
    log("robot_agent 启动 port=%d dry_run=%s" % (PORT, DRY_RUN))
    ThreadingHTTPServer(("0.0.0.0", PORT), Handler).serve_forever()

