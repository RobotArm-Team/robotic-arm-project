"""Recheck observation on an operator-started sort and preview actual flat paths."""
import math
import time

from .auto_align import measure
from .guards import LIMIT, RETURN_LIMIT
from .kinematics import calibrated, fk, solve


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
    if not all(LIMIT < p['error_px'] <= RETURN_LIMIT for p in readings):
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


def edge_path(x, y, cfg):
    """Search the shoulder boundary for a shallower grip on an isolated cube."""
    if (cfg['cube'] != 29 or cfg.get('grasp_forward_mm') != 15
            or abs(x) > 20 or not 325 <= y <= cfg['center_y'] + (cfg['side']-29)/2):
        return None
    gx,gy,z,model,tilt = calibrated(x,y,cfg)
    scale = 1 + 15/math.hypot(x,y)
    tx,ty = calibrated(x*scale,y*scale,cfg)[:2]
    base = round(model['base_zero'] - math.degrees(math.atan2(x,y)))
    if not 4 <= base <= 176:
        return None
    candidates = []
    for pitch in range(60,66):
        for elbow in range(40,85):
            pick = [base,4,elbow,86+pitch-elbow,90]
            px,py,pz = fk(pick,model)
            # Leave at least 8 mm below the top and 11 mm longitudinal overlap.
            if not z <= pz <= cfg['cube']-8 or math.hypot(px-gx,py-gy) > 3.5:
                continue
            miss = math.hypot(px-tx,py-ty)
            if miss <= cfg['cube']/2 + cfg.get('finger_depth_mm',24)/2 - 11:
                candidates.append((pz,miss,pick))
    for height,_,pick in sorted(candidates):
        above = solve(gx,gy,height+36,model,tilt+4)
        if not above or above[0] != base:
            continue
        previous = math.inf
        for i in range(21):
            q = [a+(b-a)*i/20 for a,b in zip(above,pick)]
            px,py,pz = fk(q,model)
            if pz > previous or pz < z-3.5 or math.hypot(px-gx,py-gy) > 6:
                break
            previous = pz
        else:
            return dict(above=above,pick=pick)
    return None


def preview_paths(ws, data):
    """Use the execution solver. Only an isolated far cube can use less reach."""
    stack = data.get('stack', {})
    items = data['detections']
    for obj in items:
        # A failed nominal IK sample does not rule out a nearby compensated pose.
        nominal_miss = not obj.get('reachable') and obj.get('reason') == '超出关节可达范围'
        if not nominal_miss and (not obj.get('reachable') or ws.flat_path(obj)):
            continue
        x,y = obj['xy_mm']
        a,b,w,h = obj['bbox_px']
        # A top-edge box still has a visible lower face and both lateral edges.
        # Keep this search outside the separately taught corner regions.
        central = (abs(x) <= 20 and 300 <= y <= ws.cfg['center_y'] + ws.cfg['side']/2 - ws.cfg['cube']/2 and b >= 1
                   and min(a,640-a-w,480-b-h)>2 and 100 <= w <= 160
                   and (95 <= h <= 160 or (325 <= y and 85 <= h < 95 and b <= 3 and w <= 1.75*h))
                   and obj['confidence'] >= .90 and not data.get('error')
                   and data.get('outline') and (data.get('pose') or {}).get('ok')
                   and not obj.get('source'))
        if nominal_miss and not central:
            continue
        if (len(items)==1 and stack.get('layers')==stack.get('raw')==1
                and stack.get('steady') and not stack.get('blocked')
                and not obj.get('near_offset_mm') and obj['confidence'] >= .85
                and (central or min(a,b,640-a-w,480-b-h)>2) and y>=300
                and ws.cfg.get('grasp_forward_mm')==15 and ws.cfg['cube']==29):
            # Try down to zero forward compensation. Never retract past the
            # detected coordinate or accept a pose with insufficient contact.
            for reduction in range(0 if nominal_miss else 1, 16 if central else 4):
                path = ws.flat_path(dict(obj,near_offset_mm=reduction))
                if not path:
                    continue
                if central:
                    # Compare with the full-compensation goal in the same taught
                    # frame as plan(). Raw FK has a different base zero and radius.
                    scale = 1 + 15/math.hypot(x,y)
                    gx,gy,_,model,_ = calibrated(x*scale,y*scale,ws.cfg)
                    miss = math.dist((gx,gy),fk(path['pick'],model)[:2])
                    if miss <= 14.5 + ws.cfg.get('finger_depth_mm',24)/2 - 11:
                        obj.update(reachable=True,near_offset_mm=reduction,forward_mm=15-reduction)
                        obj.pop('reason',None)
                        break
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
            if central and 'forward_mm' not in obj and edge_path(x,y,ws.cfg):
                obj.update(reachable=True,near_offset_mm=15,forward_mm=0,edge_grip=True)
                obj.pop('reason',None)
        if 'forward_mm' not in obj and not nominal_miss:
            obj.update(reachable=False,reason='补偿后无可达轨迹，请向白框中心移动积木')
