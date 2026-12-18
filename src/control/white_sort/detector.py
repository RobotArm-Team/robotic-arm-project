"""On-board inference and display geometry. No motor imports or control calls."""
import json
import time
from pathlib import Path

import cv2
import numpy as np

from .geometry import find_mat
from .kinematics import plan

HERE = Path(__file__).resolve().parent
MODEL = 'block-full-v3-map32-best'
LABELS = ('recyclable', 'hazardous', 'kitchen', 'other')


def config():
    return json.loads((HERE/'calibration.json').read_text(encoding='utf-8'))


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

    def detect(self, image, seq):
        started = time.monotonic()
        result = dict(frame_id=str(seq), model=MODEL, detections=[], outline=[], unreachable=[])
        try:
            mat = find_mat(image, self.cfg)
            result['outline'] = mat.outline()
            cap = self.limit + [[x,79] for x in range(79,-80,-3)]
            result['unreachable'] = np.rint(mat.pixels(cap)).astype(int).tolist()
        except ValueError as exc:
            mat = None
            result['error'] = str(exc)
        for cls, score, box in self.predict(image):
            x,y,w,h = box
            item = dict(class_id=cls, confidence=score, bbox_px=box, center_px=[x+w//2,y+h//2],
                        frame_id=str(seq), reachable=False)
            result['detections'].append(item)
            if mat is None:
                item['reason'] = result['error']
                continue
            uv = mat.locate(box)
            item['grasp_px'] = np.rint(mat.pixels([uv])[0]).astype(int).tolist()
            xx, yy = map(float,uv)
            item['xy_mm'] = [round(xx,1),round(yy+self.cfg['center_y'],1)]
            if max(abs(xx),abs(yy)) > mat.half + 1e-5:
                item['reason'] = '中心在白框外'
            elif score < .55:
                item['reason'] = '置信度不足'
            elif not (50 <= w <= 228 and 45 <= h <= 270):
                item['reason'] = '目标尺寸异常'
            elif not plan(*item['xy_mm'],self.cfg):
                item['reason'] = '超出关节可达范围'
            else:
                item['reachable'] = True
        items = result['detections']
        for item in items:
            if not item['reachable']:
                continue
            x,y = item['xy_mm']
            if any(other is not item and 'xy_mm' in other and
                   np.hypot(x-other['xy_mm'][0],y-other['xy_mm'][1]) < 50 for other in items):
                item.update(reachable=False,reason='相邻积木过近')
        items.sort(key=lambda i:(not i['reachable'], (i['center_px'][0]-320)**2+(i['center_px'][1]-240)**2))
        result['inference_ms'] = round((time.monotonic()-started)*1000)
        if items:
            result.update(items[0])
        return result
