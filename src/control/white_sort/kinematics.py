"""DOFBOT planar arm, millimetres. Origin is the base rotation axis at table level."""
from math import acos, atan2, cos, degrees, hypot, radians, sin, sqrt

LINK = 82.85
OFFSET = 2.15


def fk(q, cfg):
    yaw = radians(cfg['base_zero'] - q[0])
    a, b, c = [radians(90 - v) for v in q[1:4]]
    t = a + b + c
    r = LINK * (sin(a) + sin(a + b)) + cfg['tool'] * sin(t) - OFFSET * cos(t)
    z = cfg['shoulder'] + LINK * (cos(a) + cos(a + b)) + cfg['tool'] * cos(t) + OFFSET * sin(t)
    return [r * sin(yaw), r * cos(yaw), z]


def jaw_shift(x, y, jaw, cfg):
    """5 号舵机偏离参考角时抓取中心的真实位移补偿（一阶模型）。

    标定值存于 calibration.json 的 jaw_offset，单位 mm/度：
    radial 为底座指向目标的方向，lateral 为左手方向；返回需要施加到目标点上的
    反向修正量，使转腕后真实的夹爪中心仍落在积木中心。
    """
    p = cfg.get('jaw_offset') or {}
    if not p or not jaw:
        return 0.0, 0.0, 0.0
    d = jaw - p.get('deg_ref', 90)
    a = radians(atan2(x, y))
    sr = p.get('radial_mm_per_deg', 0.0) * d
    sl = p.get('lateral_mm_per_deg', 0.0) * d
    sx = sr * sin(a) + sl * cos(a)
    sy = sr * cos(a) - sl * sin(a)
    return -sx, -sy, -p.get('z_mm_per_deg', 0.0) * d


def solve(x, y, z, cfg, tilt_ref, tilt_limit=65, jaw=90, prefer=None):
    """Vary pitch with radius. Reject joint limits instead of clipping IK."""
    radius = hypot(x, y)
    yaw = degrees(atan2(x, y))
    best = None
    for tilt in range(tilt_limit + 1):
        t = radians(tilt)
        r = radius - cfg['tool'] * sin(t) - OFFSET * cos(t)
        h = z - cfg['shoulder'] + cfg['tool'] * cos(t) - OFFSET * sin(t)
        span = hypot(r, h)
        if not 0 < span < 2 * LINK or r <= 0:
            continue
        b = 2 * degrees(acos(span / (2 * LINK)))
        a = degrees(atan2(r, h)) - b / 2
        c = 180 - tilt - a - b
        # Keep the two fingertips level even at oblique edge approaches.
        q = [round(v) for v in (cfg['base_zero']-yaw, 90-a, 90-b, 90-c, jaw)]
        if not all(4 <= v <= 176 for v in q[:4]) or not 10 <= q[4] <= 170:
            continue
        xyz = fk(q, cfg)
        err = sqrt(sum((v-w)**2 for v, w in zip(xyz, (x, y, z))))
        if err > 3.5:
            continue
        score = abs(tilt - tilt_ref) + err + 0.04*abs(q[2]-40)
        if prefer and len(prefer) == 5:
            # 保持上一次验证过的关节组合，避免 1 mm 的目标抖动换成未验证的分支。
            score += 0.06*sum(abs(q[i]-prefer[i]) for i in (1, 2, 3))
        if best is None or score < best[0]:
            best = (score, q)
    # At the far teaching point the exact solution can fall below the
    # shoulder limit. Search the boundary, retaining the same FK tolerance.
    if best is None and tilt_limit > 65:
        base = round(cfg['base_zero'] - yaw)
        if not 4 <= base <= 176:
            return None
        for tilt in range(60, tilt_limit + 1):
            for elbow in range(40, 85):
                q = [base, 4, elbow, 86 + tilt - elbow, jaw]
                if not 4 <= q[3] <= 176:
                    continue
                err = sqrt(sum((v-w)**2 for v, w in zip(fk(q, cfg), (x, y, z))))
                score = err + .1 * abs(tilt - tilt_ref)
                if prefer and len(prefer) == 5:
                    score += 0.06*sum(abs(q[i]-prefer[i]) for i in (1, 2, 3))
                if err <= 3.5 and (best is None or score < best[0]):
                    best = score, q
    return best[1] if best else None


def calibrated(x, y, cfg):
    # Interpolate physical residuals, never extrapolate a changing correction
    # beyond the measured range. A radial reach limit still applies.
    radius = hypot(x, y)
    points = cfg['samples']
    i = 0 if radius <= points[1][0] else 1
    a, b = points[i:i+2]
    t = min(1, max(0, (radius-a[0])/(b[0]-a[0])))
    def residual(point):
        r, angles = point
        u,v,z = fk(angles,cfg)
        return hypot(u,v)-r, angles[0], z, sum(angles[1:4])-90
    dr, base, z, tilt = [u+(v-u)*t for u,v in zip(residual(a),residual(b))]
    scale = (radius+dr)/radius
    return x*scale, y*scale, z, dict(cfg, base_zero=base), tilt


def corner_weight(x, y, cfg):
    """Blend in the correction for diagonal picks near the base."""
    inset = (cfg['side'] - cfg['cube']) / 2
    return min(1, abs(x)/inset) * min(1, max(0, (cfg['center_y']-y)/inset))


def plan(x, y, cfg, class_id=None, jaw=90, drop=0, prefer=None):
    if abs(x) > cfg['side']/2 or abs(y-cfg['center_y']) > cfg['side']/2:
        return None
    def nominal(u, v):
        weight = corner_weight(u, v, cfg)
        px, py, pz, model, pitch = calibrated(u, v, cfg)
        pz -= weight * min(cfg['corner_drop_mm'], max(0, pz - cfg['grip_z']))
        return px, py, pz, model, pitch

    u, v = x, y
    x, y, z, model, tilt = nominal(u, v)
    z -= drop
    limit = 65
    verified = None
    # Apply the measured residual in the same frame as the inverse solver.
    for sample in cfg.get('local_teaching', []):
        cx, cy = sample['xy']
        t = hypot(u-cx, v-cy) / sample['radius']
        if t >= 1:
            continue
        gain = 1 - t*t*(3 - 2*t)
        vx, vy = sample.get('verified_xy', sample['xy'])
        if jaw == 90 and hypot(u-vx, v-vy) <= 3.5:
            verified = sample.get('verified_pose')
        limit = max(limit, 65 + round(gain * (sample.get('tilt_limit', 65) - 65)))
        ax, ay, az, anchor, pitch = nominal(cx, cy)
        q = sample['angles']
        tx, ty, tz = fk(q, anchor)
        x += gain*(tx-ax)
        y += gain*(ty-ay)
        z += gain*(tz-az)
        tilt += gain*(sum(q[1:4])-90-pitch)
    # 转腕后真实抓取中心会绕 5 号舵机轴偏出去，先把目标点反向修正，再解 IK。
    sx, sy, sz = jaw_shift(u, v, jaw, cfg)
    x += sx
    y += sy
    z += sz
    cfg = model
    pick = solve(x, y, z, cfg, tilt, limit, jaw, prefer)
    above = solve(x, y, z + 36, cfg, tilt+4, limit, jaw, prefer)
    if not pick or not above:
        return None
    floor = z-3.5
    trial = cfg.get('contact_trial') if jaw == 90 else None
    if trial and class_id == trial['class_id']:
        cx, cy = trial['xy']
        if hypot(u-cx, v-cy) <= trial['radius']:
            # The second teaching was recorded without a live detection.
            # Use only the raised pose near the post-release observation.
            if not plan(u, v, cfg, jaw=jaw, prefer=prefer):
                return None
            pick, above = trial['pick'][:], trial['above'][:]
            for q in (pick, above):
                if (len(q) != 5 or q[4] != 90 or not all(4 <= a <= 176 for a in q)
                        or not 0 <= sum(q[1:4])-90 <= limit):
                    return None
            tx, ty, z = fk(pick, cfg)
            x, y = tx + u-cx, ty + v-cy
            if sum((a-b)**2 for a,b in zip(fk(above,cfg),(x,y,z+36))) > 3.5**2:
                return None
            floor = max(trial['min_z'], z-3.5)
            verified = None
    if verified:
        def within(q, height):
            return (len(q) == 5 and q[4] == 90 and all(4 <= a <= 176 for a in q)
                    and 0 <= sum(q[1:4])-90 <= limit
                    and sum((a-b)**2 for a,b in zip(fk(q,cfg),(x,y,height))) <= 3.5**2)
        if within(verified['pick'], z) and within(verified['above'], z+36):
            pick, above = verified['pick'][:], verified['above'][:]
    # Check the full straight joint interpolation, including the approach.
    for i in range(11):
        q = [v + (w-v)*i/10 for v, w in zip(above, pick)]
        px, py, pz = fk(q, cfg)
        if pz < floor or hypot(px-x, py-y) > 6:
            return None
    return {'pick': pick, 'above': above}
