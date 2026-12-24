"""On-board inference and display geometry. No motor imports or control calls."""
import json
import base64
from functools import lru_cache
import time
from pathlib import Path

import cv2
import numpy as np

from .geometry import find_mat
from .kinematics import fk, plan

HERE = Path(__file__).resolve().parent


@lru_cache(maxsize=1)
def paper_template():
    return np.frombuffer(base64.b64decode((HERE/'paper_roll.b64').read_bytes()),
                         dtype=np.uint8).reshape(24,32)


@lru_cache(maxsize=1)
def paper_variants():
    variants = []
    for angle in range(-9, 10, 3):
        rotated = cv2.warpAffine(paper_template(), cv2.getRotationMatrix2D((16,12), angle, 1),
                                 (32,24), borderMode=cv2.BORDER_REPLICATE)
        for width in range(29,35):
            variants.append(cv2.resize(rotated, (width, round(width*.76))))
    return variants


def paper_evidence(image):
    """Single stack station only. Return a yellow seam and independent icon score."""
    hue, sat, val = cv2.split(cv2.cvtColor(image, cv2.COLOR_BGR2HSV))
    yellow = (hue >= 15) & (hue <= 35) & (sat > 85) & (val > 80)
    if yellow[225:320,205:405].sum() < 150:
        return False, 0., None
    gray = cv2.cvtColor(image[120:320,168:424], cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray, (64,50), interpolation=cv2.INTER_AREA)
    best = (0., None)
    for template in paper_variants():
        _, score, _, (u,v) = cv2.minMaxLoc(cv2.matchTemplate(small, template, cv2.TM_CCOEFF_NORMED))
        x,y,w = 168+4*u,120+4*v,4*template.shape[1]
        if score > best[0]:
            best = score, [x-6,y-7,w+12,round(w*1.5)]
    score, box = best
    seam = np.count_nonzero(yellow[225:320,205:405].sum(axis=1) >= 55) >= 3
    if not box or not seam:
        return seam, 0., None
    x,y,w,h = box
    band = yellow[y+int(h*.49):y+int(h*.65),x+6:x+w-6]
    if score < .78 or np.count_nonzero(band.mean(axis=1) > .45) < 3:
        return seam, score, None
    return True, score, box


MODEL = 'block-full-v4-corners-best'
LABELS = ('recyclable', 'hazardous', 'kitchen', 'other')


def config():
    return json.loads((HERE/'calibration.json').read_text(encoding='utf-8'))


def neighbor_blocks(item, other, cfg):
    """Check the approach axis of the calibrated wrist (servo 5 at 90°)."""
    x, y = item['xy_mm']
    u, v = other['xy_mm']
    distance = np.hypot(u-x, v-y)
    if distance >= 50:
        return False
    # Only relax the old 50 mm exclusion for two well-localized flat cubes.
    if not reliable_pair(item, other):
        return True
    radius = np.hypot(x,y)
    if radius < 1:
        return True
    # The jaws sweep laterally. Project separation along the arm, allowing
    # the neighbour any rotation. 24 mm is an estimate, not measured tooling.
    depth = abs((u-x)*x + (v-y)*y) / radius
    keepout = cfg['cube']/np.sqrt(2) + cfg.get('finger_depth_mm', 24)/2 + 6
    return bool(depth < keepout)


def reliable_pair(item, other):
    for obj in (item, other):
        a, b, w, h = obj['bbox_px']
        if (obj['confidence'] < .75 or min(a,b,640-a-w,480-b-h) <= 2
                or not 50 <= w <= 228 or not 45 <= h <= 270):
            return False
    return True


def near_offset(item, other, cfg):
    """Keep the jaw sweep on the base side of a diagonal pair."""
    if not reliable_pair(item, other):
        return None
    point, obstacle = map(lambda o: np.array(o['xy_mm']), (item, other))
    radius = np.linalg.norm(point)
    if (not 39 <= np.linalg.norm(point-obstacle) < 50
            or radius >= np.linalg.norm(obstacle) or radius < 1):
        return None
    depth = cfg.get('finger_depth_mm', 24)
    clearance = cfg['cube']/np.sqrt(2) + depth/2 + 6
    forward = cfg['grasp_forward_mm']
    for offset in np.arange(1, cfg['cube']/2+.01, .5):
        path = plan(*(point*(1+(forward-offset)/radius)), cfg)
        if not path:
            continue
        for q in np.linspace(path['above'], path['pick'], 21):
            tip = np.array(fk(q,cfg)[:2])
            r = np.linalg.norm(tip)
            if r < 1 or obstacle @ (tip/r) - (r-forward) < clearance:
                break
        else:
            # Retain at least 11 mm of longitudinal finger contact.
            if np.linalg.norm(point-tip*(1-forward/r)) <= cfg['cube']/2+depth/2-11:
                return float(offset)
    return None


def check_neighbors(items, cfg):
    pair = len(items)==2 and all(o['reachable'] for o in items)
    for item in items:
        if not item['reachable']:
            continue
        for other in items:
            if other is item or 'xy_mm' not in other or not neighbor_blocks(item, other, cfg):
                continue
            offset = near_offset(item, other, cfg) if pair else None
            if offset:
                item.update(near_offset_mm=offset, reason='近侧夹取')
            else:
                item.update(reachable=False, reason='相邻积木过近')
            break


class Detector:
    def __init__(self, cfg, weights=None):
        import onnxruntime as ort
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 3
        opts.inter_op_num_threads = 1
        opts.add_session_config_entry('session.intra_op.allow_spinning', '0')
        path = weights or HERE.parent/'models'/(MODEL+'.onnx')
        self.net = ort.InferenceSession(str(path), opts, providers=['CPUExecutionProvider'])
        self.cfg = cfg
        self.limit = []
        for x in range(-79, 80, 4):
            self.limit.append([x, self.max_y(x)])
        self.limit.append([79, self.max_y(79)])

    def max_y(self, x):
        for y in range(79, -80, -1):
            if plan(x, self.cfg['center_y'] + y, self.cfg):
                return y
        return -79

    def predict(self, image):
        # The exported YOLO head outputs [1, 4 xywh + 4 class scores, 3549].
        padded = cv2.copyMakeBorder(cv2.resize(image, (416,312)), 52,52,0,0,
                                    cv2.BORDER_CONSTANT, value=(114,114,114))
        blob = cv2.dnn.blobFromImage(padded, 1/255., swapRB=True)
        pred = self.net.run(None, {'images':blob})[0][0].T
        boxes, scores, labels = [], [], []
        for row in pred[pred[:,4:].max(axis=1) >= .35]:
            cls = int(row[4:].argmax())
            u, v, w, h = map(float, row[:4])
            x1, y1 = max(0, round((u-w/2)/.65)), max(0, round((v-52-h/2)/.65))
            x2, y2 = min(640, round((u+w/2)/.65)), min(480, round((v-52+h/2)/.65))
            if x2-x1 < 15 or y2-y1 < 15:
                continue
            boxes.append([x1,y1,x2-x1,y2-y1])
            scores.append(float(row[4+cls]))
            labels.append(LABELS[cls])
        for i in np.asarray(cv2.dnn.NMSBoxes(boxes,scores,.35,.45)).flatten():
            yield labels[i], round(scores[i],4), boxes[i]

    def edge_predictions(self, image):
        items = list(self.predict(image))
        # Retry only dark, clipped corners. Keep all original neighbours.
        for top, patch in [(True, image[:35,400:600]), (False, image[435:,:95])]:
            if np.mean(patch.max(axis=2) < 95) < .12:
                continue
            def in_corner(box):
                x,y,w,h = box
                return (x >= 365 and y <= 6) if top else (x <= 3 and y >= 270)
            matches = [a for a in items if in_corner(a[2])]
            if not top and len(matches) == 1 and matches[0][0] != 'recyclable':
                b,g,r = cv2.split(patch.astype(np.float32))
                if np.mean((b-g > 22) & (b-r > 30) & (b > 42)) > .40:
                    # Keep the original geometry; require model confirmation
                    # on the same cube after extending the clipped edges.
                    original = matches[0]
                    ox,oy,ow,oh = original[2]
                    padded = cv2.copyMakeBorder(image,0,28,28,0,cv2.BORDER_REPLICATE)
                    confirmed = [s for c,s,(x,y,w,h) in self.predict(padded[28:,:640])
                                 if c == 'recyclable' and s >= .55 and x <= 5
                                 and abs(y+28-oy) <= 16 and abs(x+w-28-ox-ow) <= 24
                                 and h >= 160 and oh >= 150 and oy+oh >= 470]
                    items[items.index(original)] = (
                        ('recyclable', max(confirmed), original[2]) if confirmed
                        else (original[0], 0., original[2]))
                    continue
            if len(matches) > 1 or (matches and matches[0][1] >= .55):
                continue
            if top:
                retry = cv2.LUT(image, np.uint8(255*(np.arange(256)/255.)**.45))
            else:
                padded = cv2.copyMakeBorder(image,0,28,28,0,cv2.BORDER_REPLICATE)
                retry = cv2.flip(padded[28:,:640], 1)
            for cls, score, box in self.predict(retry):
                x,y,w,h = box
                if not top:
                    x = 640-x-w
                    if h < 160 or x+w <= 28 or y+28 > 330:
                        continue
                    left = max(0, x-28)
                    box = [left,y+28,x+w-28-left,min(h,452-y)]
                if score < .55 or not in_corner(box):
                    continue
                if cls != 'recyclable' or np.mean(
                    patch[:,:,0].astype(float) - patch[:,:,2] > 24) < .10:
                    continue
                if matches:
                    if cls != matches[0][0]:
                        continue
                    items.remove(matches[0])
                items.append((cls,score,box))
                break
        return [item for item in items if not self.border_echo(image, item, items)]

    @staticmethod
    def border_echo(image, item, items):
        # A duplicate of the top-left cube can trail down the black mat edge.
        # Only discard a non-cube shape with a visibly empty lower half.
        x,y,w,h = item[2]
        if not (x <= 2 and y <= 50 and w < 50 and h > 270 and h > 6*w):
            return False
        bottoms = [b+d for _,s,(a,b,c,d) in items if s >= .55 and a <= 3
                   and b <= 6 and c >= 100 and 110 <= d <= 185]
        if len(bottoms) != 1 or y+h-bottoms[0] < 120:
            return False
        tail = image[bottoms[0]:y+h, x:x+w]
        return (np.mean(tail.min(axis=2) > 145) > .94
                and np.mean(np.ptp(tail, axis=2) > 40) < .01)

    def detect(self, image, seq):
        started = time.monotonic()
        result = dict(frame_id=str(seq), model=MODEL, detections=[], outline=[], unreachable=[])
        try:
            mat = find_mat(image, self.cfg)
            if self.cfg.get('return_view_px') or self.cfg.get('empty_view_px'):
                from .guards import alignment
                result['pose'] = alignment(mat.corners,self.cfg)
            result['outline'] = mat.outline()
            cap = self.limit + [[x,79] for x in range(79,-80,-3)]
            result['unreachable'] = np.rint(mat.pixels(cap)).astype(int).tolist()
        except ValueError as exc:
            mat = None
            result['error'] = str(exc)
        predictions = self.edge_predictions(image)
        if not predictions or max(p[1] for p in predictions) < .55:
            # 暗光/逆光兜底：原图不可信时用增亮图再跑一次，取更可信的一组。
            enhanced = cv2.convertScaleAbs(image, alpha=1.18, beta=12)
            improved = self.edge_predictions(enhanced)
            if improved and (not predictions
                             or max(p[1] for p in improved) > max(p[1] for p in predictions)):
                predictions = improved
        seam, similarity, paper = paper_evidence(image)
        original = None
        if paper and len(predictions) <= 1:
            if predictions:
                original, _, (px,py,pw,ph) = predictions[0]
                if abs(px+pw/2-paper[0]-paper[2]/2)>20 or abs(py-paper[1])>24 or not 140<=ph<=220:
                    paper = None
            if paper:
                predictions = [('other', round(similarity,4), paper)]
        else:
            paper = None
        for cls, score, box in predictions:
            x,y,w,h = box
            item = dict(class_id=cls, confidence=score, bbox_px=box, center_px=[x+w//2,y+h//2],
                        frame_id=str(seq), reachable=False)
            if paper:
                item.update(model_class_id=original, source='paper_roll')
            result['detections'].append(item)
            if mat is None:
                item['reason'] = result['error']
                continue
            uv = mat.locate(box)
            if cls == 'other' and uv[0] > 0:
                uv = mat.refine_upper_right(image, box, uv)
            else:
                uv = mat.refine_upper_contact(image, box, uv)
            item['grasp_px'] = np.rint(mat.pixels([uv])[0]).astype(int).tolist()
            xx, yy = map(float,uv)
            item['xy_mm'] = [round(xx,1),round(yy+self.cfg['center_y'],1)]
            if max(abs(xx),abs(yy)) > mat.half + 1e-5:
                item['reason'] = '中心在白框外'
            elif seam and not paper and abs(x+w/2-305)<65 and 120<=y<=230 and cls!='other':
                item['reason'] = '黄色边缘与分类冲突，请确认顶面图案'
            elif score < .55:
                item['reason'] = '置信度不足'
            elif not (50 <= w <= 228 and 45 <= h <= 270):
                item['reason'] = '目标尺寸异常'
            elif not plan(*item['xy_mm'],self.cfg,cls):
                item['reason'] = '超出关节可达范围'
            else:
                item['reachable'] = True
        items = result['detections']
        check_neighbors(items, self.cfg)
        items.sort(key=lambda i:(not i['reachable'], (i['center_px'][0]-320)**2+(i['center_px'][1]-240)**2))
        result['inference_ms'] = round((time.monotonic()-started)*1000)
        if items:
            result.update(items[0])
        elif seam and mat is not None:
            result['error'] = '检测到黄色边缘，卷纸图案待确认'
        return result
