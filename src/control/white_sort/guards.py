"""Observation and selection checks. Never send motor commands from here."""
import math
import numpy as np
from .geometry import rectify

LIMIT = 50.0
# The extra two pixels allow recovery only, never a descent.
RETURN_LIMIT = LIMIT + 2.0


def alignment(corners, cfg):
    ref = cfg.get('return_view_px', cfg.get('empty_view_px'))
    if ref is None:
        raise ValueError('缺少观察位标定')
    delta = np.asarray(corners) - rectify(ref)
    if delta.shape != (4,2) or not np.isfinite(delta).all():
        raise ValueError('白区角点无效')
    error = float(np.linalg.norm(delta, axis=1).max())
    shift = np.median(delta,axis=0)
    return dict(reference=ref, shift=shift.round(1).tolist(),
                error_px=round(error,2), limit_px=LIMIT, return_limit_px=RETURN_LIMIT, ok=error<=LIMIT)


def require_pose(pose):
    if not pose or not pose['ok']:
        raise ValueError('观察位未通过，请核对地图、底座和相机位置' if not pose else
                         '白框偏离观察位 %.1f 像素，停止取件，请复核标定' % pose['error_px'])


def priority(obj, obstacles, anchor):
    """Rank confirmed flat targets by centre distance from the base in mm."""
    xy = obj.get('xy_mm')
    if not xy or len(xy) != 2 or not all(math.isfinite(v) for v in xy):
        return (math.inf,)
    # A previous frame can only break a tie, never outrank a nearer cube.
    return (math.hypot(*xy), *single_priority(obj, obstacles, anchor), *xy)


def single_priority(obj, obstacles, anchor):
    xy = obj.get('xy_mm')
    if not xy:
        return (True, True, 0, 0, math.inf)
    locked = (anchor and anchor.get('reachable') and obj.get('reachable')
              and obj['class_id']==anchor['class_id']
              and bool(obj.get('near_offset_mm'))==bool(anchor.get('near_offset_mm'))
              and math.dist(xy,anchor['xy_mm'])<5)
    distances = sorted(math.dist(xy,o['xy_mm']) for o in obstacles if o.get('xy_mm'))
    clearance = min(75,distances[1]) if len(distances)>1 else 75
    return (not locked, bool(obj.get('near_offset_mm')), -int(clearance//10),
            -int(obj.get('confidence',0)*10), math.hypot(*xy))


def wrist_preview(item, obstacles, cfg):
    """Planar approximation only. No servo mapping, no motion authorization."""
    xy = np.array(item['xy_mm'],dtype=float)
    if np.linalg.norm(xy)<1 or any(not o.get('xy_mm') for o in obstacles):
        return None
    offsets = [np.array(o['xy_mm'])-xy for o in obstacles if math.dist(o['xy_mm'],xy)>0]
    if not offsets:
        return None
    base = math.atan2(xy[1],xy[0])
    keepout = cfg['cube']/math.sqrt(2)+cfg.get('finger_depth_mm',24)/2+6
    def score(deg):
        a = base + math.radians(deg)
        return min(abs(float(d @ [math.cos(a),math.sin(a)]))-keepout for d in offsets)
    best = max(range(-90,91,5),key=lambda a:(score(a),-abs(a)))
    return dict(relative_deg=best, margin_mm=round(score(best),1), preview_only=True)
