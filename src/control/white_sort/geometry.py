"""Camera geometry for the outlined 158 mm mat. All image coordinates are 640 x 480."""
import cv2
import numpy as np

CENTER = np.array([320., 240.])
# Radial coefficient fitted to samples on all four straight black lines.
def rectify(p):
    delta = np.asarray(p) - CENTER
    return CENTER + delta * (1 + .066 * np.sum(delta**2, axis=-1, keepdims=True) / 320**2)


def distort(p):
    delta = np.asarray(p) - CENTER
    out = delta
    for _ in range(7):
        out = delta / (1 + .066 * np.sum(out**2, axis=-1, keepdims=True) / 320**2)
    return CENTER + out


def transform(matrix, pts):
    return cv2.perspectiveTransform(np.asarray(pts, dtype=np.float64).reshape(1, -1, 2), matrix)[0]


def find_mat(image, cfg):
    """Robustly fit the four lines, ignoring cube faces, rounded corners and shadows."""
    if image.shape[:2] != (480, 640):
        raise ValueError('相机分辨率变化，需重新标定')
    grey = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    # Dark ridges, rather than a filled contour, tolerate partially obscured sides.
    kernel = np.ones((13, 13), np.uint8)
    ridge = cv2.morphologyEx(grey, cv2.MORPH_BLACKHAT, kernel)
    ys, xs = np.where((ridge > 55) & (grey < 150))
    points = rectify(np.column_stack([xs, ys]))
    ref = rectify(cfg['corners'])
    lines = []
    short_edge = False
    for a, b in zip(ref, np.roll(ref, -1, axis=0)):
        v = b-a
        n = np.array([-v[1], v[0]]) / np.linalg.norm(v)
        t = (points-a) @ v / (v @ v)
        keep = (t > .10) & (t < .90) & (abs((points-a) @ n) < 65)
        line = points[keep]
        if len(line) < 165:
            # 画面下缘常把近边截掉一段。只按标定方向加实测平移补线，
            # 不再重新拟合，避免用半截边缘求出倾斜的边。
            if short_edge or len(line) < 70:
                raise ValueError('白框不完整，请恢复观察姿态')
            shift = float(np.median((line-a) @ n))
            short_edge = True
            short_side = len(lines)
            lines.append(np.array([n[0], n[1], -(n @ a)-shift]))
            continue
        # A cube at the bottom can hide a corner and leave only a short
        # segment in frame. Vote for a ridge parallel to the calibrated edge
        # before fitting, so the cube's own dark edges cannot tilt the line.
        offsets = (line-a) @ n
        hist = np.bincount(np.rint(offsets).astype(int)+65, minlength=131)
        peak = np.argmax(np.convolve(hist, np.ones(10), mode='same'))-65
        segment = line[abs(offsets-peak) < 9]
        if len(segment) < 160:
            raise ValueError('白框边缘遮挡过多')
        vx, vy, x, y = cv2.fitLine(segment.astype('float32'), cv2.DIST_WELSCH, 0, .01, .01).flatten()
        # The wrist camera can settle ~2.1 degrees off after a bin return.
        # Allow up to ~3 degrees, then validate the fitted quadrilateral below.
        if abs(n @ [vx, vy]) > .052:
            raise ValueError('白框方向异常，请恢复观察姿态')
        coeff = np.array([-vy, vx, vy*x - vx*y])
        good = abs(line @ coeff[:2] + coeff[2]) < 4
        bins = len(np.unique((t[keep][good]*12).astype(int)))
        if good.sum() < 160 or bins < 2:
            raise ValueError('白框边缘遮挡过多')
        if bins < 4:
            # Check extra support near the ends without fitting to rounded
            # corners. Require a continuous run, not isolated dark pixels.
            aligned = (t > .045) & (t < .955) & (abs(points @ coeff[:2] + coeff[2]) < 3)
            support = np.histogram(t[aligned], bins=48, range=(0,1))[0]
            if (np.convolve((support >= 10).astype(int), np.ones(16), 'valid').max() == 16
                    and np.count_nonzero(aligned) >= 320):
                lines.append(coeff)
                continue
            if short_edge or np.ptp(t[keep][good]) * np.linalg.norm(v) < 75:
                raise ValueError('白框边缘遮挡过多')
            short_edge = True
            short_side = len(lines)
        lines.append(coeff)
    corners = []
    for i in range(4):
        h = np.cross(lines[i-1], lines[i])
        if abs(h[2]) < .4:
            raise ValueError('白框透视异常')
        corners.append(h[:2]/h[2])
    corners = np.asarray(corners)
    def lengths(quad):
        return np.linalg.norm(np.roll(quad, -1, axis=0) - quad, axis=1)
    if np.max(np.abs(lengths(corners) / lengths(ref) - 1)) > .10:
        raise ValueError('白框边长异常，请恢复观察姿态')
    if np.max(np.linalg.norm(corners-ref, axis=1)) > 75:
        raise ValueError('当前画面偏离标定范围')
    mat = Mat(corners, cfg)
    # Empty mat at [83,126,2,1,90]. Shadow can truncate the near edge and a
    # stack can hide the far edge or the centre cross. Any short side may fall
    # back to the calibrated corners plus a small translation, so a tall stack
    # no longer blocks the whole white-area pipeline.
    if short_edge and cfg.get('empty_view_px'):
        reference = rectify(cfg['empty_view_px'])
        # Fit only translation. Keep the calibrated shape when the partial
        # bottom line is noisy, and reject inconsistent corner displacements.
        delta = corners-reference
        shift = np.median(delta,axis=0)
        if (np.linalg.norm(shift) <= 18 and
                np.max(np.linalg.norm(delta-shift,axis=1)) < 12 and
                np.max(np.linalg.norm(delta,axis=1)) < 22):
            return Mat(reference+shift,cfg)
    if short_edge:
        # 不再要求看到画面中心的十字：积木塔会把它完全遮住。
        # 改用标定角点作参照，短边用"参考角点+整体平移"的刚性四边形替代，
        # 只校验剩余三条边与参考形状是否一致。
        reference = rectify(cfg['empty_view_px']) if cfg.get('empty_view_px') else ref
        delta = corners-reference
        shift = np.median(delta,axis=0)
        if (np.linalg.norm(shift) <= 30 and
                np.max(np.linalg.norm(delta-shift,axis=1)) <= 20):
            return Mat(reference+shift,cfg)
        raise ValueError('白框短边定位偏差过大，请恢复观察姿态')
    return mat


class Mat:
    def __init__(self, corners, cfg):
        self.cfg = cfg
        self.half = cfg['side'] / 2
        self.corners = np.asarray(corners)
        self.quad = np.float32([[-1,1],[1,1],[1,-1],[-1,-1]]) * self.half
        self.H = cv2.getPerspectiveTransform(np.float32(corners), self.quad)
        self.inv = np.linalg.inv(self.H)

    def pixels(self, xy):
        return distort(transform(self.inv, xy))

    def world(self, uv):
        return transform(self.H, rectify(uv))

    def locate(self, box):
        # Estimate the uncut centre of a box truncated by the image boundary.
        x, y, w, h = box
        p = np.array([x+w/2, y+h/2])
        xy = self.world([p])[0]
        for d, limit in enumerate([640,480]):
            a, size = box[d], box[d+2]
            # NMS boxes on the clipped near-left cube end 3-8 px above the frame.
            bottom_clip = d == 1 and x <= 2 and y >= 270 and a+size >= limit-8
            if a <= 2 or a+size >= limit-2 or bottom_clip:
                delta = np.eye(2)[d] * self.cfg['cube'] / 2
                extent = abs(np.diff(self.pixels([xy-delta, xy+delta]),axis=0)[0,d])
                full = max(size, extent*self.cfg['box_scale'][d])
                p[d] = a+size-full/2 if a <= 2 else a+full/2
        # Correct the apparent shift due to the 29 mm cube's height.
        return (self.world([p])[0]-self.cfg['center_bias'])*self.cfg['depth_factor']

    def refine_upper_contact(self, image, box, xy):
        """Locate the face-to-shadow transition even when the top is clipped."""
        x, y, w, h = box
        # A shadow under a cube clipped on both axes extends the box by up
        # to 100 px. Search the original image for the contact line.
        double_clip = x <= 3 and xy[0] < 0
        if not (y <= 6 and 100 <= w <= 175 and 55 <= h <= (185 if double_clip else 160)
                and 45 <= abs(xy[0]) <= 76 and 30 <= xy[1] <= 74):
            return xy
        mid = x + w//2
        profile = np.median(image[:170, mid-32:mid+32], axis=1)
        peak = profile.max(axis=1)
        lo, hi = max(38, h-(100 if double_clip else 65)), min(145, h+10)
        r = lo + int(np.argmin(peak[lo:hi]))
        if min(peak[r-14], peak[r+14]) - peak[r] < 6:
            return xy
        # On a coloured face the shadow starts just beyond the darkest row.
        sat = np.ptp(profile, axis=1) / np.maximum(peak, 1)
        if sat[r] > .55 and sat[r+8] < sat[r] - .15:
            r += 3
        front = self.world([[mid, r]])[0]
        if abs(front[0]-xy[0]) > 9 or not 34 <= front[1] <= 57:
            return xy
        # Map each edge into the coordinate frame of its own taught point.
        offset = 52.4 - 46.5 if xy[0] > 0 else 46.8 - 48.5
        lateral = xy[0]
        if xy[0] < 0:
            # Measure the visible red face just above the contact line. The
            # clipped box centre includes the side face and cast shadow.
            band = image[r-12:r-5, x:x+w].astype(np.int16)
            red = band[:,:,2] - band[:,:,:2].max(axis=2) > 18
            cols = np.flatnonzero(red.sum(axis=0) >= 5)
            if len(cols) and cols[0] > 0 and cols[-1] < w-1:
                ends = self.world([[x+int(j), r] for j in (cols[0], cols[-1])])
                width = ends[1,0] - ends[0,0]
                centre = ends[:,0].mean()
                if (25 <= width <= 35 and len(cols) >= .9*(cols[-1]-cols[0]+1)
                        and abs(centre-xy[0]) <= 7):
                    lateral = centre
        return np.array([lateral, front[1] + offset])

    def refine_upper_right(self, image, box, xy):
        """Track the front contact line relative to the taught yellow cube."""
        x, y, w, h = box
        if not (y <= 2 and 105 <= w <= 165 and 65 <= h <= 150
                and 50 <= xy[0] <= 74 and 40 <= xy[1] <= 70):
            return xy
        # The detector includes varying amounts of shadow below a clipped cube.
        # Use a wide median to suppress the small printed symbol on the face.
        mid = x + w//2
        roi = image[:h+22, mid-36:mid+36]
        grey = cv2.cvtColor(roi, cv2.COLOR_BGR2GRAY)
        profile = np.median(grey, axis=1)
        start = max(35, h-50)
        r = start + int(np.argmin(profile[start:h+6]))
        if min(profile[r-14], profile[r+14]) - profile[r] < 5:
            return xy
        front = self.world([[mid, r]])[0]
        # Reference front edge is 46.5 mm beyond the mat centre. Map its
        # displacement to the same coordinates as the original teaching point.
        refined = 52.4 + front[1] - 46.5
        if abs(front[0] - xy[0]) > 8 or abs(refined - xy[1]) > 10:
            return xy
        return np.array([xy[0], refined])

    def yaw(self, image, box, cube=29):
        """平放积木的棱方向，单位度，0 表示与白板边平行，取值 0..90。

        斜视下积木轮廓沿视线被拉长，靠亮度块或外接框都会偏到视线方向。
        但积木的水平棱（顶面四边、与白板的接触边）映射到白板平面后方向严格
        等于积木朝向，竖直棱也只是差一个视差量。因此取检测框内较长且落在框内
        的线段，按其在白板平面上的方向加权投票，取最居中者。证据不足时返回
        None，调用方据此保持默认腕角。
        """
        x, y, w, h = box
        pad = 40
        x0, y0 = max(0, int(x-pad)), max(0, int(y-pad))
        x1, y1 = min(image.shape[1], int(x+w+pad)), min(image.shape[0], int(y+h+pad))
        if x1-x0 < 44 or y1-y0 < 44:
            return None
        k = 2
        crop = cv2.resize(image[y0:y1, x0:x1], None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        grey = cv2.GaussianBlur(cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY), (3, 3), 0)
        lines = cv2.HoughLinesP(cv2.Canny(grey, 35, 100), 1, np.pi/360, 22,
                                minLineLength=int(13*k), maxLineGap=6)
        if lines is None:
            return None
        rows = []
        for a, b, c, d in lines.reshape(-1, 4):
            mx, my = (a+c)/2./k + x0, (b+d)/2./k + y0
            if not (x-4 <= mx <= x+w+4 and y-4 <= my <= y+h+4):
                continue
            p = self.world([[x0+a/k, y0+b/k], [x0+c/k, y0+d/k]])
            dv = p[1]-p[0]
            # 水平棱在白板平面上被视差放大到约 1.2 倍；明显更短的多为顶面图标笔画。
            length = float(np.hypot(*dv))
            if not .55*cube <= length <= 1.55*cube:
                continue
            rows.append((min(length, .85*cube), float(np.degrees(np.arctan2(dv[1], dv[0]))) % 90))
        if len(rows) < 3:
            return None
        def gaps(ang):
            return [min(abs((a-ang) % 90), 90-abs((a-ang) % 90)) for _, a in rows]
        best = min(rows, key=lambda r: sum(w*g for (w, _), g in zip(rows, gaps(r[1]))))
        dev = gaps(best[1])
        total = sum(w for w, _ in rows)
        near = [(w, a) for (w, a), g in zip(rows, dev) if g <= 11]
        if sum(w for w, _ in near) < .5*total:
            return None
        # 两条互相垂直的棱在 90 度周期里同一角度，用倍角加权平均消除跨零跳变。
        w2 = np.array([w for w, _ in near])
        a2 = np.radians([2*a for _, a in near])
        return float(np.degrees(np.arctan2((w2*np.sin(a2)).sum(), (w2*np.cos(a2)).sum()))/2) % 90

    def outline(self):
        return np.rint(self.pixels([a+(b-a)*t/12 for a,b in
            zip(self.quad, np.roll(self.quad,-1,axis=0)) for t in range(12)])).astype(int).tolist()
