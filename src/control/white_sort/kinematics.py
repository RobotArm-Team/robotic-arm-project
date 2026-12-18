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


def solve(x, y, z, cfg, tilt_ref):
    """Vary pitch with radius. Reject joint limits instead of clipping IK."""
    radius = hypot(x, y)
    yaw = degrees(atan2(x, y))
    best = None
    for tilt in range(0, 66):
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
        q = [round(v) for v in (cfg['base_zero']-yaw, 90-a, 90-b, 90-c, 90)]
        if not all(4 <= v <= 176 for v in q[:4]) or not 10 <= q[4] <= 170:
            continue
        xyz = fk(q, cfg)
        err = sqrt(sum((v-w)**2 for v, w in zip(xyz, (x, y, z))))
        if err > 3.5:
            continue
        score = abs(tilt - tilt_ref) + err + 0.04*abs(q[2]-40)
        if best is None or score < best[0]:
            best = (score, q)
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


def plan(x, y, cfg):
    if abs(x) > cfg['side']/2 or abs(y-cfg['center_y']) > cfg['side']/2:
        return None
    weight = corner_weight(x, y, cfg)
    # Local compensation for repeatable lateral displacement upon closure.
    # Taper to zero without moving any centre-line teaching points.
    for sample in cfg.get('local_corrections', []):
        cx, cy = sample['xy']
        t = min(1, hypot(x-cx, y-cy) / sample['radius'])
        gain = 1 - t*t*(3 - 2*t)
        x += gain*sample['delta'][0]
        y += gain*sample['delta'][1]
    x, y, z, cfg, tilt = calibrated(x,y,cfg)
    # The near teaching point is higher than the centre. Seat the jaws
    # slightly deeper on angled approaches, never below the centre setting.
    z -= weight * min(cfg['corner_drop_mm'], max(0, z - cfg['grip_z']))
    pick = solve(x, y, z, cfg, tilt)
    above = solve(x, y, z + 36, cfg, tilt+4)
    if not pick or not above:
        return None
    # Check the full straight joint interpolation, including the approach.
    for i in range(11):
        q = [v + (w-v)*i/10 for v, w in zip(above, pick)]
        px, py, pz = fk(q, cfg)
        if pz < z-3.5 or hypot(px-x, py-y) > 6:
            return None
    return {'pick': pick, 'above': above}
