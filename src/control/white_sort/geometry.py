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
        if abs(n @ [vx, vy]) > .035:
            raise ValueError('白框方向异常，请恢复观察姿态')
        coeff = np.array([-vy, vx, vy*x - vx*y])
        good = abs(line @ coeff[:2] + coeff[2]) < 4
        if good.sum() < 160 or len(np.unique((t[keep][good]*12).astype(int))) < 4:
            raise ValueError('白框边缘遮挡过多')
        lines.append(coeff)
    corners = []
    for i in range(4):
        h = np.cross(lines[i-1], lines[i])
        if abs(h[2]) < .4:
            raise ValueError('白框透视异常')
        corners.append(h[:2]/h[2])
    corners = np.asarray(corners)
    if np.max(np.linalg.norm(corners-ref, axis=1)) > 75:
        raise ValueError('当前画面偏离标定范围')
    return Mat(corners, cfg)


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
            if a <= 2 or a+size >= limit-2:
                delta = np.eye(2)[d] * self.cfg['cube'] / 2
                extent = abs(np.diff(self.pixels([xy-delta, xy+delta]),axis=0)[0,d])
                full = max(size, extent*self.cfg['box_scale'][d])
                p[d] = a+size-full/2 if a <= 2 else a+full/2
        # Correct the apparent shift due to the 29 mm cube's height.
        return (self.world([p])[0]-self.cfg['center_bias'])*self.cfg['depth_factor']

    def outline(self):
        return np.rint(self.pixels([a+(b-a)*t/12 for a,b in
            zip(self.quad, np.roll(self.quad,-1,axis=0)) for t in range(12)])).astype(int).tolist()
