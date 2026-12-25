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


def shadow_cross(dark, contrast):
    """Verify narrow printed strokes independently of a broad cube shadow."""
    if dark.shape != (101,101) or contrast.shape != dark.shape:
        return False
    ink = dark & (contrast > 55)
    if ink.mean() > .20:
        return False
    axes = []
    for plane in (ink, ink.T):
        # A ridge must extend on both sides of the projected centre.
        scores = []
        for k in range(40,61):
            width = plane[:,k-5:k+6].sum(axis=1)
            supported = (width >= 2) & (width <= 9)
            if supported[:40].sum() >= 30 and supported[-40:].sum() >= 30:
                scores.append((supported.sum(), plane[:,k].sum(), -abs(k-50), k))
        if not scores or max(scores)[0] < 78:
            return False
        axes.append(max(scores)[-1])
    x,y = axes
    return ink[y-3:y+4,x-3:x+4].sum() >= 15


def partial_return_cross(grey, mat, cfg):
    '''Two exposed tips may diagnose a shifted return, never approve a pick.'''
    from .guards import alignment, RETURN_LIMIT
    if not cfg.get('return_view_px'):
        return False
    pose = alignment(mat.corners, cfg)
    if (pose['ok'] or pose['error_px'] > RETURN_LIMIT
            or not 10 <= pose['shift'][0] <= 19 or not 13 <= pose['shift'][1] <= 21):
        return False
    x,y = np.rint(mat.pixels([[0,0]])[0]).astype(int)
    if not (270 <= x <= 350 and 185 <= y <= 280):
        return False

    def stroke(pixels, length):
        # Thin ink, white on both sides, continuous and centred on the axis.
        for k in range(6,19):
            dark = (pixels[:,k-2:k+3] < 110).sum(axis=1) >= 4
            light = np.minimum(pixels[:,k-6],pixels[:,k+6]) > 150
            if np.convolve((dark & light).astype(int),np.ones(length),'valid').max() == length:
                return True
        return False

    return (stroke(grey[y-48:y-10,x-12:x+13],23) and
            stroke(grey[y-12:y+13,x+40:x+71].T,16))


def find_mat(image, cfg, *, diagnose_drift=False):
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
            raise ValueError('白框不完整，请恢复观察姿态')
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
            good_bottom = int(good.sum())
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
    # Empty mat at [83,126,2,1,90]. Shadow can truncate the near edge
    # while a stack covers the cross. Require all four measured corners.
    if short_edge and cfg.get('empty_view_px') and short_side == 2:
        reference = rectify(cfg['empty_view_px'])
        # Fit only translation. Keep the calibrated shape when the partial
        # bottom line is noisy, and reject inconsistent corner displacements.
        delta = corners-reference
        shift = np.median(delta,axis=0)
        if (np.linalg.norm(shift) <= 10 and
                np.max(np.linalg.norm(delta-shift,axis=1)) < 6 and
                np.max(np.linalg.norm(delta,axis=1)) < 13):
            return Mat(reference+shift,cfg)
    if (diagnose_drift and short_edge and short_side == 2 and good_bottom >= 400
            and partial_return_cross(grey, mat, cfg)):
        return mat  # pose.ok is false, normal return and full recheck required
    if short_edge:
        # Require both arms of the printed centre cross near the projection.
        x, y = np.rint(mat.pixels([[0, 0]])[0]).astype(int)
        patch = grey[y-50:y+51, x-50:x+51] < 110
        if patch.shape != (101, 101) or any(
            np.count_nonzero(a[:, 36:65].any(axis=1)) < 78
            for a in (patch, patch.T)
        ):
            raise ValueError('白框短边无法通过中心十字复核')
        if patch.mean() > .25 and not shadow_cross(patch, ridge[y-50:y+51, x-50:x+51]):
            raise ValueError('白框短边无法通过中心十字复核')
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

    def outline(self):
        return np.rint(self.pixels([a+(b-a)*t/12 for a,b in
            zip(self.quad, np.roll(self.quad,-1,axis=0)) for t in range(12)])).astype(int).tolist()
