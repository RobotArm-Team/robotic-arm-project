"""Recheck observation on an operator-started sort and preview actual flat paths."""
import math
import time

from .auto_align import measure
from .guards import LIMIT
from .kinematics import fk


def prepare_view(ws, ctrl):
    stamp, view = ws.snapshot
    pose = view.get('pose')
    if not pose or pose.get('ok') or ws.agent.DRY_RUN:
        return
    if not (0 <= time.monotonic()-stamp < 1.6 and view.get('outline')
            and not view.get('error') and view.get('stack', {}).get('steady')):
        raise ValueError('等待新的稳定画面后再启动分拣')
    ws.phase = '分拣前复核观察位'
    readings = measure(ws, ctrl)
    if all(p['ok'] for p in readings):
        return
    if not all(LIMIT < p['error_px'] <= 31 for p in readings):
        raise ValueError('观察位偏移过大或不稳定，取消自动回位')
    target = ws.cfg.get('settled_observe')
    if target != [86,128,2,1,90]:
        raise ValueError('当前观察位未标定自动回位')
    arm = ctrl._ensure_arm()
    for i,angle in enumerate(target+[60],1):
        ws.check(ctrl)
        value = arm.Arm_serial_servo_read(i)
        if value is None or not abs(value-angle) <= (1 if i == 6 else 3):
            raise ValueError('请检查关节位置和夹爪状态，取消自动回位')
    if time.monotonic()-ws.last_poll > 3 or ws.last_poll_gap > ws.align_started:
        raise ValueError('页面失联，取消自动回位')
    ws.check(ctrl)
    ws.observe_pose(ctrl,compensate=True)
    ws.snapshot = 0, {}
    ws.last_scene = (None,None)
    ws.moving = False
    ws.phase = '已自动回位，重新识别目标'


def preview_paths(ws, data):
    """Use the execution solver. Only an isolated far cube can use less reach."""
    stack = data.get('stack', {})
    items = data['detections']
    for obj in items:
        if not obj.get('reachable') or ws.flat_path(obj):
            continue
        x,y = obj['xy_mm']
        a,b,w,h = obj['bbox_px']
        if (len(items)==1 and stack.get('layers')==stack.get('raw')==1
                and stack.get('steady') and not stack.get('blocked')
                and not obj.get('near_offset_mm') and obj['confidence'] >= .85
                and min(a,b,640-a-w,480-b-h)>2 and y>=300
                and ws.cfg.get('grasp_forward_mm')==15 and ws.cfg['cube']==29):
            for reduction in (1,2,3):
                path = ws.flat_path(dict(obj,near_offset_mm=reduction))
                if not path:
                    continue
                tx,ty,_ = fk(path['pick'],ws.cfg)
                radius = math.hypot(tx,ty)
                if radius <= 15:
                    continue
                # Same minimum longitudinal contact as the adjacent-cube planner.
                contact = 14.5 + ws.cfg.get('finger_depth_mm',24)/2 - 11
                if math.dist((x,y),(tx*(1-15/radius),ty*(1-15/radius))) <= contact:
                    obj.update(near_offset_mm=reduction,forward_mm=15-reduction)
                    break
        if 'forward_mm' not in obj:
            obj.update(reachable=False,reason='补偿后无可达轨迹，请向白框中心移动积木')
