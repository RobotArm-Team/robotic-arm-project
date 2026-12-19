"""Track a single stack relative to its lower seam. The table plane, never the apparent upper box, defines XY."""
from collections import deque
from pathlib import Path
from functools import lru_cache
import json
from math import hypot
import time
import numpy as np
import cv2
from .geometry import find_mat
from .kinematics import calibrated, solve, fk
try:
    from .estimate_stack_height import estimate
except ModuleNotFoundError:
    from tools.estimate_stack_height import estimate


def trajectory(x, y, n, cfg):
    if n not in (1,2,3,4) or abs(x)>10 or not 223<=y<=248:
        return None
    x,y,z,model,tilt = calibrated(x,y,cfg)
    z += (n-1)*cfg['cube']
    pick = solve(x,y,z,model,tilt)
    above = solve(x,y,z+36,model,tilt+4)
    if not pick or not above:
        return None
    for i in range(11):
        q = [a+(b-a)*i/10 for a,b in zip(pick,above)]
        u,v,h = fk(q,model)
        if hypot(x-u,y-v)>5 or abs(h-z-3.6*i)>4:
            return None
    return dict(pick=pick,above=above)


def tall_profile(im,n,items):
    """Find the two lower seams and distinguish a cropped face from a top."""
    gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    lines = cv2.createLineSegmentDetector().detect(gray)[0]
    if lines is None:
        return None
    seams = []
    near = []
    for x,y,u,v in lines.reshape(-1,4):
        if abs(x-u)>50 and abs(y-v)<.18*abs(x-u) and min(x,u)<285 and max(x,u)>254:
            near.append(float(y+(270-x)*(v-y)/(u-x)))
        # At the lower seam the printed label often hides the left half.
        right_segment = 289 < min(y,v) < 306 and min(x,u)<305 and abs(x-u)>38
        if ((right_segment or (abs(x-u)>48 and min(x,u)<287))
                and abs(y-v)<.21*abs(x-u) and max(x,u)>277):
            seams.append(float(y+(285-x)*(v-y)/(u-x)))
    # A dark coloured top can touch the image border at three layers.
    # Require the visible top plane, its front edge, the seam below it
    # and a second box ending at the base. Never use darkness alone.
    if n == 4 and len(items) == 2:
        upper, lower = sorted(items, key=lambda obj: obj['bbox_px'][1])
        x,y,w,h = upper['bbox_px']
        u,v,b,d = lower['bbox_px']
        edges = [a for a in near if 55<a<85]
        joins = [a for a in near if 170<a<198 and abs(a-y-h)<14]
        if (edges and joins and y<6 and 175<w<220 and abs(x+w/2-265)<20
                and upper['confidence']>=.80 and abs(u+b/2-280)<22
                and 105<v<165 and 335<v+d<368):
            edge,join = float(np.median(edges)),float(np.median(joins))
            sat = cv2.cvtColor(im,cv2.COLOR_BGR2HSV)[:,:,1]
            if (100<join-edge<127 and 153<v+d-join<183
                    and np.mean(sat[5:50,210:325]>90)>.8
                    and np.median(gray[5:50,210:325])-np.median(gray[90:155,210:325])>12):
                return 3,join+86,join
    # At the near edge of the station the bottom seam can be visible only
    # on its left half. Require a matching upper seam and a cropped face.
    bottom = [a for a in near if 306<=a<=325]
    if bottom:
        a = float(np.median(bottom))
        tops = [b for b in near if 164<a-b<190 and 120<b<160]
        middle = [b for b in near if 78<a-b<98]
        if tops and middle and np.mean(gray[30:90,180:320]<140)>.90:
            return 4,a,float(np.median(tops))+86
        if n==3 and middle and np.mean(gray[:25,208:310]<140)<.4:
            return 3,a,float(np.median(middle))
        # Printed bars on the bottom cube can mimic a near seam. Prefer
        # a measured seam coincident with a single confident upper box.
        if n==2 and len(items)==1 and items[0]['confidence']>=.7:
            x,y,w,h = items[0]['bbox_px']
            aligned = [v for v in seams if 244<v<305 and abs(v-y-h)<12]
            if aligned and abs(a-y-h)>34 and abs(x+w/2-285)<40 and 94<=w<=225:
                return 2,float(np.median(aligned)),None
        if n==2 and np.mean(gray[30:70,200:320]>145)>.8:
            return 2,a,None
    base = [a for a in seams if 244<a<305]
    if any(a>290 for a in base):
        base = [a for a in base if a>290]
    if n == 2 and base:
        # The stripes printed on the upper face also produce parallel lines.
        # Prefer the lowest cluster across the two blocks.
        return 2,float(np.median([v for v in base if v>=max(base)-8])),None
    pairs = [(a,b) for a in base for b in seams
             if 149<b<221 and 75<a-b<105]
    # A full top face can cover the seam. Check both the top boundary and
    # its own box against the measured bottom seam, not just the side slope.
    if base and np.mean(gray[:25,208:310]<140)<.4:
        a = float(np.median(base))
        if n == 3 and pairs:
            # A merged box may run past the seam. Use both measured seams
            # to locate the visible top cube independently of that box.
            lower, upper = np.median(pairs,axis=0)
            return 3,float(lower),float(upper)
        for obj in items:
            x,y,w,h = obj['bbox_px']
            if (y<25 and 148<w<255 and abs(x+w/2-275)<30 and
                    abs(y+h-(a-82))<24 and obj['confidence']>=.70):
                return 3,a,a-82
    if not pairs:
        return None
    a,b = np.median(pairs,axis=0)
    # Require both silhouette edges near the top of the fixed view.
    rows = np.arange(28,78)
    mask = gray[rows,115:414]<130
    left = mask.argmax(axis=1)+115
    width = 299-mask[:,::-1].argmax(axis=1)-mask.argmax(axis=1)
    if not 155 < np.median(width) < 230 or not 130 < np.median(left) < 210:
        return None
    slope = np.median(left[-10:])-np.median(left[:10])
    if slope <= 3:
        return None
    # A fourth front face extends to the image edge. Reject occlusion/gaps.
    if np.mean(gray[:25,208:310]<140)<.90:
        return None
    return 4,float(a),float(b)


@lru_cache(maxsize=1)
def apple_feature():
    path = Path(__file__).with_name('apple_core.json')
    return np.asarray(json.loads(path.read_text(encoding='utf8')),np.uint8)


def apple_match(im):
    """Compare only the icon on the exposed fourth face, independent of YOLO."""
    gray = cv2.cvtColor(im[:135,105:420],cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray,(105,45),interpolation=cv2.INTER_AREA)
    return float(cv2.matchTemplate(small,apple_feature(),cv2.TM_CCOEFF_NORMED).max())


def stack_anchor(im, items):
    """Find the lower seam from a vertical column of faces, independent of the cross."""
    boxes = [o['bbox_px'] for o in items if o['confidence'] >= .50 and
             85 <= o['bbox_px'][2] <= 270 and o['bbox_px'][3] >= 55]
    if not boxes:
        return None
    centers = [x+w/2 for x,y,w,h in boxes]
    if max(centers)-min(centers) > 82:
        return None
    cx = int(np.median(centers))
    if not 85 <= cx <= 555:
        return None
    gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    # Search for repeated horizontal boundaries across the face. A cast
    # shadow below the base has no repeated seams.
    band = im[:,cx-48:cx+48].astype(np.int16)
    strength = np.median(np.max(np.abs(band[6:]-band[:-6]),axis=2),axis=1)
    peaks = [j+3 for j in range(45,407) if strength[j] >= 16 and
             strength[j] == strength[j-10:j+11].max()]
    chains = [(a,b,c) for a in peaks for b in peaks if 68 <= b-a <= 119
              for c in peaks if 61 <= c-b <= 106 and 210 <= c <= 390
              and abs((b-a)-(c-b)) <= 25 and a >= 65]
    if not chains or min(y for x,y,w,h in boxes) > 35:
        return None
    # A cropped fourth front face must fill the upper part of this column.
    if np.mean(gray[15:65,cx-42:cx+42] < 145) < .75:
        return None
    a,b,c = max(chains,key=lambda t: sum(min(60,strength[k-3]) for k in t)
                - abs(t[2]-t[1]-82)-abs(t[1]-t[0]-95))
    # Measure both sides above the lowest seam, away from the shadow.
    strip = gray[c-35:c-10,cx-135 if cx>=135 else 0:cx+136]
    left = max(0,cx-135)
    mask = np.median(strip,axis=0) < 145
    cols = np.flatnonzero(mask)+left
    if len(cols)<75 or not 90 <= cols[-1]-cols[0] <= 220:
        return None
    return int((cols[0]+cols[-1])//2), c, a, b


class Stack:
    def __init__(self):
        self.samples = deque(maxlen=5)
        self.single_points = deque(maxlen=5)
        self.offset = 0
        self.anchor = None
        self.last = 0

    def observe(self, im, data, cfg, stamp, detector=None):
        anchor = stack_anchor(im, data['detections']) if data.get('outline') else None
        if (anchor is None) != (self.anchor is None) or (anchor and
                hypot(anchor[0]-self.anchor[0], anchor[1]-self.anchor[1]) > 12):
            self.samples.clear()
            self.single_points.clear()
        self.anchor = anchor
        if not anchor:
            # Recenter off-axis stacks even when a seam is hidden by a label.
            boxes = [o['bbox_px'] for o in data['detections'] if o['confidence'] >= .5
                     and 85 <= o['bbox_px'][2] <= 270]
            centers = [x+w/2 for x,y,w,h in boxes]
            if (not data.get('outline') or not centers or max(centers)-min(centers)>75
                    or min(y for x,y,w,h in boxes)>125
                    or max(y+h for x,y,w,h in boxes)-min(y for x,y,w,h in boxes)<260
                    or abs(np.median(centers)-285)<35):
                if self.offset:
                    self.samples.clear()
                    self.single_points.clear()
                    self.offset = 0
                return self._observe(im,data,cfg,stamp,detector)
            cx = int(np.median(centers))
            seam = None
        else:
            cx, seam, upper, middle = anchor
        # Never pass a translated image to the table-plane calibration.
        mat = find_mat(im,cfg)
        dx = cx-285
        if abs(dx-self.offset)>12:
            self.samples.clear()
            self.single_points.clear()
        self.offset = dx
        local = cv2.warpAffine(im,np.float32([[1,0,-dx],[0,1,0]]),(640,480),
                               borderValue=(190,190,190))
        shifted = dict(data, detections=[dict(o,bbox_px=[o['bbox_px'][0]-dx,
                       *o['bbox_px'][1:]]) for o in data['detections']])
        info = self._observe(local,shifted,cfg,stamp,detector,mat,dx)
        if info.get('detection'):
            obj = info['detection']
            obj['bbox_px'][0] += dx
            obj['center_px'][0] += dx
        if seam is not None:
            info['seam_px'] = [cx,seam]
            from .height_projection import seam_base, check_height
            preview = seam_base(mat,[cx,seam],cfg)
            if preview is not None:
                info['preview_xy'] = preview
                info['preview_error'] = check_height(mat,preview,cfg,[seam,middle,upper])
                if info.get('ready') and hypot(preview[0]-info['xy_mm'][0],
                                               preview[1]-info['xy_mm'][1]) > 6:
                    info.update(ready=False,blocked=True,reason='底座与接缝定位不一致，仅预览')
        if abs(dx) >= 35 and (anchor or info.get('raw') != 1):
            info.update(ready=False, blocked=True, reason='已跟踪偏移目标，抓取位置待标定，仅预览')
        return info

    def _observe(self, im, data, cfg, stamp, detector, mat=None, dx=0):
        if stamp-self.last > 1.6:
            self.samples.clear()
            self.single_points.clear()
        self.last = stamp
        n = estimate(im)
        gray = cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
        # Reject side occlusions even when the object itself is stationary.
        obstructed = any(np.mean(gray[60:310,x:x+55]<140)>.25 for x in (60,420))
        tall = (np.mean(gray[40:90,207:310]<140)>.8 and
                np.mean(gray[250:310,245:330]<140)>.8)
        if obstructed and (tall or n in (2,3,4)):
            self.samples.clear()
            self.single_points.clear()
            return dict(raw='unknown',layers='unknown',blocked=True,ready=False,
                        reason='取件区有遮挡，请保持区域清空')
        profile = tall_profile(im,n,data['detections']) if data.get('outline') and n!=1 else None
        corroborated = bool(profile and profile[0] == 4 and self.anchor and abs(profile[1]-self.anchor[1]) < 12)
        if self.anchor:
            _, seam, upper, middle = self.anchor
            profile = (4, seam, middle)
        if profile:
            n = profile[0]
        if tall and n==1:
            n = 'unknown'
        target = None
        point = None
        if n != 'unknown' and data.get('outline'):
            # Bottom of the top cube in this fixed view. Exclude lower boxes.
            bottom = [0,354,265,179,85][n]
            if profile and n in (2,3):
                bottom = profile[1] if n==2 else profile[2]
            boxes = []
            for item in data['detections']:
                x,y,w,h = item['bbox_px']
                if n == 1:
                    # Use the calibrated ground point for the last block.
                    # The stack can shift when the penultimate cube is lifted.
                    if (len(data['detections']) == 1 and item.get('reachable')
                            and item.get('xy_mm') is not None and not data.get('error')
                            and item['confidence'] >= .70):
                        boxes.append(item)
                elif (abs(x+w/2-285)<40 and 94<=w<=225 and
                        abs(y+h-bottom)<34 and item['confidence']>=.7):
                    boxes.append(item)
            if profile and n in (2,3,4) and detector is not None and (n==4 or len(boxes)!=1):
                # The full-frame detector can merge two faces. Isolate the
                # upper face using the measured third/second seam.
                cut = self.anchor[2] if self.anchor else int(round(profile[2]-86 if n==4 else bottom))
                crop = im.copy()
                crop[cut:] = 175
                icon = apple_match(im) if n==4 else 0
                candidates = [(label,score,box) for label,score,box in detector.predict(crop)
                              if (score>=.70 or icon>=.88) and box[1]<={2:125,3:30,4:6}[n]
                              and 145<=box[2]<=274 and abs(box[0]+box[2]/2-(285 if n==2 else 267))<(48 if n==4 else 40)
                              and abs(box[1]+box[3]-cut)<26]
                boxes = []
                if len(candidates)==1:
                    target,score,box = candidates[0]
                    if icon>=.88:
                        target,score = 'kitchen',round(icon,4)
                    elif icon>.70 and target!='kitchen':
                        target = None
                    data['stack_top'] = dict(class_id=target,confidence=score,bbox_px=box,
                        source='apple_icon' if icon>=.88 else 'yolo',
                        center_px=[box[0]+box[2]//2,box[1]+box[3]//2],reachable=False)
            if len(boxes)==1:
                target = boxes[0]['class_id']
                if n == 1:
                    point = boxes[0].get('xy_mm')
        self.single_points.append(point)
        self.samples.append((n,target))
        stable = len(self.samples)==5 and sum(a==n for a,_ in self.samples)>=4
        info = dict(raw=n, layers=n if stable else 'unknown', ready=False, blocked=bool(tall),
                    reason='等待层数稳定')
        if data.get('stack_top'):
            info['detection'] = data['stack_top']
        if data.get('error'):
            return dict(info, reason=data['error'])
        if not stable or n=='unknown':
            return info
        if not target or self.samples.count((n,target))<4:
            return dict(info,reason='未稳定识别顶层类别')
        if n == 1:
            # The ordinary table-plane calibration is valid on the final cube.
            # Do not require a contrast edge between the cube and its shadow.
            points = [p for p, sample in zip(self.single_points, self.samples)
                      if p is not None and sample == (1,target)]
            if point is None or sum(hypot(x-point[0],y-point[1]) < 4 for x,y in points) < 4:
                return dict(info,reason='等待单层抓取点稳定')
            xy = np.median(points, axis=0).round(1).tolist()
            ok = bool(trajectory(*xy,1,cfg))
            return dict(info,top=target,xy_mm=xy,ready=ok,
                        reason='' if ok else '单层位置超出逐层抓取范围')
        if mat is None:
            mat = find_mat(im,cfg)
        # Estimate the base from the lower front contact line, excluding shadows.
        gray = im.astype(float).mean(axis=2)
        grad = np.abs(gray[322:362,248:323]-gray[319:359,248:323])
        edges = np.argmax(grad,axis=0)
        valid = (grad.max(axis=0)>14)
        if profile:
            # Estimate the base from the bottom seam and the visible left
            # contour of the 29 mm bottom cube, not the dark cast shadow.
            row = profile[1]+68
            left = np.argmax(gray[int(row)-14:int(row)-4,165:290]<132,axis=1)+165
            if np.ptp(left)>9 or not 196<=np.median(left)<=266:
                return dict(info,reason='底块侧边不清晰')
            col = float(np.median(left))+63
        elif valid.sum()<32 or np.std(edges[valid])>8:
            return dict(info,reason='底层接触线不清晰')
        else:
            row = 321+float(np.median(edges[valid]))
            col = 286
        x,y = mat.world([[col+dx,row]])[0]
        xy = [round(float(x),1), round(float(y)+cfg['center_y']+cfg['cube']/2,1)]
        info.update(xy_mm=xy, top=target, lift_mm=(n-1)*cfg['cube'])
        if profile:
            from .height_projection import check_height
            seams = [profile[1]]
            if n >= 3:
                seams.append(profile[2])
            if self.anchor:
                seams.append(self.anchor[2])
            residual = check_height(mat,xy,cfg,seams)
            info['projection_error_px'] = residual
            if residual is None or residual > 18:
                return dict(info, blocked=True, reason='接缝与底座透视不符，仅预览')
        if self.anchor and not corroborated:
            return dict(info, top=target, reason="接缝推测层数，等待独立确认，仅预览")
        if self.anchor and not 244 <= self.anchor[1] <= 325:
            return dict(info, top=target, reason='接缝超出已标定深度，仅预览')
        path = trajectory(*xy,n,cfg)
        return dict(info, top=target, xy_mm=xy, ready=bool(path),
                    reason='' if path else '底座超出已验证的抓取范围，仅预览')


def matches(a,b):
    return (a.get('ready') and b.get('ready') and a['layers']==b['layers']
            and a['top']==b['top'] and np.linalg.norm(np.subtract(a['xy_mm'],b['xy_mm']))<4)


class SceneCheck:
    """Reject changing frames. This is not a personnel safety sensor."""
    def __init__(self):
        self.previous = None
        self.last = 0

    @staticmethod
    def thumbnail(im):
        return cv2.resize(im,(80,60),interpolation=cv2.INTER_AREA)

    @staticmethod
    def changed(a,b):
        diff = cv2.absdiff(a,b).max(axis=2)
        return np.count_nonzero(diff>28)>24

    def update(self,im,stamp):
        image = self.thumbnail(im)
        steady = (self.previous is not None and stamp-self.last<1.6
                  and not self.changed(self.previous,image))
        self.previous,self.last = image,stamp
        return steady


class SceneChanged(Exception):
    """Abort only the pending plan before the first servo write."""


def run_stack(ws,ctrl):
    previous = None
    while True:
        ws.verify(ctrl,ws.cfg['observe'],3)
        start = time.monotonic()
        ws.phase = '自动识别当前层数与顶层'
        anchor = None
        seen = set()
        first = None
        count = 0
        empty = 0
        while True:
            ws.check(ctrl)
            now = time.monotonic()
            if now-ws.last_poll>3:
                raise ValueError('页面已断开，停止逐层分拣')
            if now-start>30:
                raise ValueError('30 秒内没有稳定的新目标，已结束自动分拣')
            stamp, view = ws.snapshot
            item = view.get('stack',{})
            fresh = stamp>start and 0<=now-stamp<1.6
            if fresh and view.get('frame_id') not in seen:
                seen.add(view.get('frame_id'))
                valid = (view.get('outline') and not view.get('error')
                         and item.get('steady',False))
                if valid and item.get('ready'):
                    empty = 0
                    if not anchor or not matches(anchor,item):
                        anchor,first,count = item,stamp,0
                    count += 1
                    ws.phase = '正在核对 %d 层 · 等待画面稳定' % item['layers']
                    if previous and (item['layers'] != previous['layers']-1 or
                                     np.linalg.norm(np.subtract(item['xy_mm'],previous['xy_mm'])) > 8):
                        ws.phase = '等待原堆减少一层，位置或高度异常时暂停'
                    elif count>=5 and stamp-first>=2:
                        path = trajectory(*item['xy_mm'],item['layers'],ws.cfg)
                        if not path:
                            raise ValueError('顶层轨迹不可达')
                        ws.check(ctrl)
                        try:
                            ws.cycle(ctrl,dict(item,class_id=item['top']),path)
                        except SceneChanged:
                            anchor,count = None,0
                            ws.phase = '目标变化，自动重新识别'
                            continue
                        if previous and item['layers']==previous['layers']-1:
                            ctrl.auto_cycles += 1
                        previous = item
                        break
                else:
                    anchor,count = None,0
                    if (valid and previous and previous['layers']==1 and not item.get('blocked') and item.get('raw')=='unknown'
                            and not view.get('_obstacles',view.get('detections',[]))):
                        empty += 1
                        ws.phase = '未检测到目标，正在复核取件区'
                        if empty>=5 and now-start>=5:
                            if previous['layers']==1:
                                ctrl.auto_cycles += 1
                            ctrl.last_sort = dict(ok=True,removed=True,class_id=previous['top'])
                            return
                    else:
                        empty = 0
                        ws.phase = item.get('reason') or '画面变化，等待重新定位'
            elif not fresh:
                anchor,count,empty = None,0,0
            ctrl._wait(.1)
