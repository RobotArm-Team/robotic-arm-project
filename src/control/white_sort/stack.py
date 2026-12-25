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


def blue_base_seam(im, upper, center=295):
    """Check both label margins for a transition to a blue bottom face."""
    blue = im[:, :, 0].astype(float) - im[:, :, 2]
    rows = []
    for start in (center-50, center+35):
        signal = np.median(blue[245:305, start:start+20], axis=1)
        candidates = np.flatnonzero((signal[:-12] < 10) &
                                     (signal[12:] >= 16) &
                                     (signal[12:] - signal[:-12] >= 13))
        if not len(candidates) or np.ptp(candidates) > 16:
            return None
        rows.append(float(np.median(candidates)) + 251)
    seam = sum(rows)/2
    if 0 <= rows[0]-rows[1] <= 15 and (upper is None or 75 < seam-upper < 99):
        return seam


def cropped_three(gray, im, lines, items):
    """Disambiguate a bright cropped top from a fourth vertical face."""
    for obj in items:
        x,y,w,h = obj['bbox_px']
        cx = int(x+w/2)
        if y > 5 or not 165 <= w <= 220 or abs(cx-285) >= 40:
            continue
        band = gray[:,cx-55:cx+55].astype(float)
        if np.median(band[5:55]) < 145 or np.median(band[100:160]) > 110:
            continue
        drops = band[55:96] - band[63:104]
        edge = np.argmax(drops,axis=0)+59
        if np.sum((drops.max(axis=0)>50) & (abs(edge-np.median(edge))<10)) < 75:
            continue
        joins = []
        for a,b,c,d in lines.reshape(-1,4):
            if abs(a-c)>75 and min(a,c)<cx<max(a,c) and abs(b-d)<.2*abs(a-c):
                joins.append(float(b+(cx-a)*(d-b)/(c-a)))
        upper = [r for r in joins if 175<r<202 and 98<r-np.median(edge)<122]
        if upper:
            mid = float(np.median(upper))
            low = blue_base_seam(im,mid,cx)
            if low is not None and any(abs(r-low)<6 for r in joins):
                return 3,low,mid


def blue_gap(im, lines):
    """Two nearly parallel edges enclosing the narrow blue rim."""
    for a in lines:
        for b in lines:
            if not 3 < b-a < 9 or not 250 < a < 300:
                continue
            strip = im[int(a)-5:int(b)+6,260:340].astype(np.int16)
            blue = (strip[:,:,0]-strip[:,:,2]>18) & (strip[:,:,1]<40)
            if blue.any(axis=0).sum()>=65 and blue.mean()<.55:
                return b


def tall_profile(im,n,items):
    """Find the two lower seams and distinguish a cropped face from a top."""
    gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    lines = cv2.createLineSegmentDetector().detect(gray)[0]
    if lines is None:
        return None
    if n == 4:
        profile = cropped_three(gray, im, lines, items)
        if profile:
            return profile
    seams = []
    near = []
    long_joins = []
    fragments = []
    for x,y,u,v in lines.reshape(-1,4):
        if n == 2 and abs(x-u)>45 and abs(y-v)<.16*abs(x-u):
            fragments.append((min(x,u),max(x,u),float(y+(295-x)*(v-y)/(u-x))))
        if (n == 2 and abs(x-u)>95 and abs(y-v)<.16*abs(x-u)
                and min(x,u)<260 and max(x,u)>330):
            long_joins.append(float(y+(295-x)*(v-y)/(u-x)))
        if abs(x-u)>50 and abs(y-v)<.18*abs(x-u) and min(x,u)<285 and max(x,u)>254:
            near.append(float(y+(270-x)*(v-y)/(u-x)))
        # At the lower seam the printed label often hides the left half.
        right_segment = 289 < min(y,v) < 306 and min(x,u)<305 and abs(x-u)>38
        if ((right_segment or (abs(x-u)>48 and min(x,u)<287))
                and abs(y-v)<.21*abs(x-u) and max(x,u)>277):
            seams.append(float(y+(285-x)*(v-y)/(u-x)))
    if n == 2 and fragments:
        gap = blue_gap(im,long_joins)
        if gap is not None:
            return 2,gap,None
        # The short edge of a printed icon below the blue rim can otherwise
        # displace the estimated base toward the arm when YOLO merges boxes.
        rim = blue_base_seam(im, None, 295)
        if rim is not None:
            aligned = [j for j in long_joins if abs(j-rim)<8]
            if aligned:
                return 2,float(np.median(aligned)),None
            # Require a continuous dark blue strip across the face when
            # the line detector splits its edges. Use the lower lip.
            band = im[int(rim)-10:int(rim)+13,260:340].astype(np.int16)
            blue_strip = (band[:,:,0]-band[:,:,2]>15) & (band[:,:,1]<55)
            cols = np.flatnonzero(blue_strip.any(axis=0))
            if len(cols)>=65:
                lip = int(rim)+12-blue_strip[::-1,cols].argmax(axis=0)
                if np.ptp(lip)<16 and 1<np.median(lip)-rim<10:
                    return 2,float(np.median(lip)),None
            # A broken rim must span both margins with a consistent slope.
            for l,r,j in fragments:
                for u,v,k in fragments:
                    if (225<l<260 and 285<r<315 and -10<u-r<22 and 335<v<390
                            and abs(j-k)<5 and abs(j-rim)<5 and abs(k-rim)<5):
                        lips = [z for a,b,z in fragments if b-a>85 and a<295<b
                                and 3<z-rim<10]
                        if lips:
                            return 2,float(np.median(lips)),None
    if n == 2 and 1 <= len(items) <= 2:
        obj = min(items, key=lambda item: item['bbox_px'][1])
        x,y,w,h = obj['bbox_px']
        center = int(x+w/2)
        if (obj['confidence'] >= .70 and 145 <= w <= 210 and
                40 <= y <= 125 and abs(center-285) < 40):
            seam = blue_base_seam(im, None, center)
            if seam is not None and abs(y+h-seam) < 12:
                if len(items) == 1:
                    return 2,seam,None
                bottom = max(items, key=lambda item: item['bbox_px'][1])
                bx,by,bw,bh = bottom['bbox_px']
                if (bottom['class_id'] == 'recyclable' and abs(bx+bw/2-center)<20
                        and abs(by-seam)<22 and abs(by+bh-seam-68)<20):
                    return 2,seam,None
    if n == 3:
        for obj in items:
            x,y,w,h = obj['bbox_px']
            joins = [a for a in seams if 175 < a < 205 and abs(a-y-h)<23]
            if (joins and y<10 and 155<w<220 and abs(x+w/2-285)<20
                    and obj['confidence'] >= .70):
                # Use the lower lip of the dark gap between the two faces.
                upper = max(joins)
                lower = blue_base_seam(im, upper)
                if lower is not None:
                    return 3,lower,upper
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


def four_projection(cfg):
    # Effective focal length from two 29 mm triple stacks at the fixed station.
    # Applies only to checking height, never to arm coordinates or lift.
    if cfg['cube'] == 29 and cfg['corners'] == [[76,38],[536,16],[642,437],[2,462]]:
        return dict(cfg, stack_projection_focal_px=1123.)
    return cfg


def apple_match(im):
    """Compare only the icon on the exposed fourth face, independent of YOLO."""
    gray = cv2.cvtColor(im[:135,105:420],cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray,(105,45),interpolation=cv2.INTER_AREA)
    templates = (apple_feature(), cv2.resize(apple_feature(),(42,24)))
    return max(float(cv2.matchTemplate(small,t,cv2.TM_CCOEFF_NORMED).max()) for t in templates)


@lru_cache(maxsize=1)
def battery_templates():
    return np.asarray(json.loads(Path(__file__).with_name('red_battery.json').read_text()), np.uint8)


def clipped_battery(im):
    """Recover a cropped top print only with both icons, rim and two seams."""
    gray = cv2.cvtColor(im, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray[:240,160:440],(70,60),interpolation=cv2.INTER_AREA)
    top,side = battery_templates()
    _,a,_,(u,v) = cv2.minMaxLoc(cv2.matchTemplate(small,top[8:],cv2.TM_CCOEFF_NORMED))
    if v>4 or a<.88:
        _,a,_,(u,v) = cv2.minMaxLoc(cv2.matchTemplate(small,top[2:],cv2.TM_CCOEFF_NORMED))
        v += 6
    _,b,_,(i,j) = cv2.minMaxLoc(cv2.matchTemplate(small,side,cv2.TM_CCOEFF_NORMED))
    x = 160+4*u
    if min(a,b)<.88 or v>9 or abs(i-u)>2 or abs(j-v-21)>2 or not 205<=x<=260:
        return None
    rim = im[:72,x-35:x-12].astype(np.int16)
    if ((rim[:,:,2]-rim[:,:,0]>35)&(rim[:,:,2]-rim[:,:,1]>30)).any(axis=1).sum()<50:
        return None
    lines = cv2.createLineSegmentDetector().detect(gray)[0]
    if lines is None:
        return None
    cx = x+60
    rows = [y+(cx-l)*(z-y)/(r-l) for l,y,r,z in lines.reshape(-1,4)
            if abs(r-l)>65 and abs(z-y)<.16*abs(r-l) and min(l,r)<cx<max(l,r)]
    upper = [y for y in rows if abs(y-4*j-100)<12]
    if not upper:
        return None
    seam = float(np.median(upper))
    lower = [y for y in rows if 78<y-seam<98]
    if not lower:
        return None
    return (3,float(np.median(lower)),seam), dict(class_id='hazardous',
        confidence=round(min(a,b),4),bbox_px=[x-28,0,176,round(seam)],
        source='red_battery',center_px=[cx,round(seam/2)],reachable=False)


def red_battery_top(im, profile):
    """Confirm the two visible icons and red rim at the three-layer station."""
    if not profile or profile[0] != 3 or not 205 <= profile[2] <= 235:
        return None
    gray = cv2.cvtColor(im[:240,160:440], cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray,(70,60),interpolation=cv2.INTER_AREA)
    hits = []
    for template in battery_templates():
        _,score,_,(u,v) = cv2.minMaxLoc(cv2.matchTemplate(small,template,cv2.TM_CCOEFF_NORMED))
        if score < .88:
            return None
        hits.append((160+4*u,4*v,score))
    (x,y,a),(xx,yy,b) = hits
    if (not 205 <= x <= 260 or y > 16 or abs(xx-x)>8 or
            abs(yy-y-116)>8 or abs(yy+100-profile[2])>12):
        return None
    rim = im[y:y+92,x-35:x-12].astype(np.int16)
    red = (rim[:,:,2]-rim[:,:,0]>35) & (rim[:,:,2]-rim[:,:,1]>30)
    if red.any(axis=1).sum() < 60:
        return None
    return dict(class_id='hazardous',confidence=round(min(a,b),4),
                bbox_px=[x-28,y,176,round(profile[2])-y],source='red_battery',
                center_px=[x+60,round((y+profile[2])/2)],reachable=False)


def upper_join(gray, cx, middle, peak):
    """Prefer a full-width seam over short horizontal edges on a label."""
    if middle >= 150:
        strip = gray[middle-135:middle-83,cx-70:cx+50].astype(float)
        contrast = np.minimum(strip[:-20],strip[20:]) - strip[10:-10]
        support = (contrast > 12).sum(axis=1)
        if support.max() >= 90:
            rows = np.flatnonzero(support >= .95*support.max())
            if np.ptp(rows) < 12:
                return middle-125+int(np.median(rows))
    lines = cv2.createLineSegmentDetector().detect(gray)[0]
    if lines is None:
        return peak
    edges = []
    for x,y,u,v in lines.reshape(-1,4):
        if (abs(x-u) >= 125 and abs(y-v) < .15*abs(x-u)
                and min(x,u)<cx-65 and max(x,u)>cx+30):
            row = y+(cx-x)*(v-y)/(u-x)
            if 95 <= middle-row <= 123 and row >= 65:
                edges.append(row)
    if not edges:
        return peak
    edge = int(round(max(edges)))
    return edge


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
    if not chains:
        return None
    if min(y for x,y,w,h in boxes) > 35 and not (
            abs(cx-285)<35 and apple_match(im) >= .88):
        return None
    # A cropped fourth front face must fill the upper part of this column.
    if np.mean(gray[15:65,cx-42:cx+42] < 145) < .75:
        return None
    a,b,c = max(chains,key=lambda t: sum(min(60,strength[k-3]) for k in t)
                - abs(t[2]-t[1]-82)-abs(t[1]-t[0]-95))
    a = upper_join(gray,cx,b,a)
    # Measure both sides above the lowest seam, away from the shadow.
    strip = gray[c-35:c-10,cx-135 if cx>=135 else 0:cx+136]
    left = max(0,cx-135)
    mask = np.median(strip,axis=0) < 145
    cols = np.flatnonzero(mask)+left
    if len(cols)<75 or not 90 <= cols[-1]-cols[0] <= 220:
        return None
    return int((cols[0]+cols[-1])//2), c, a, b


def separate_cubes(data, cfg):
    """Positive evidence for distinct table objects, independent of pick clearance."""
    boxes = data.get('detections', [])
    if len(boxes) < 2 or not data.get('outline') or data.get('error'):
        return False
    for i, obj in enumerate(boxes):
        x,y,w,h = obj['bbox_px']
        if (obj.get('confidence',0) < .75 or not obj.get('xy_mm')
                or not (85 <= w <= 228 and 100 <= h <= 245 and .72*w <= h <= 1.53*w)
                or y <= 2 or (not obj.get('reachable') and obj.get('reason') != '相邻积木过近')):
            return False
        for other in boxes[:i]:
            a,b,c,d = other['bbox_px']
            dx = abs(x+w/2-a-c/2)
            gap = max(y-b-d, b-y-h)
            u,v = np.subtract(obj['xy_mm'],other['xy_mm'])
            if hypot(u,v) < cfg['cube']*1.2:
                return False
            if not ((gap >= 14 and abs(v) >= cfg['cube']*1.5)
                    or (dx >= .62*max(w,c) and abs(u) >= cfg['cube'])):
                return False
    return True


def staggered_rows(im, data, cfg):
    '''Resolve staggered rows when perspective closes the gap between boxes.'''
    items = data.get('detections', [])
    if (len(items) < 2 or cfg['cube'] != 29 or not data.get('outline')
            or data.get('error') or not (data.get('pose') or {}).get('ok')):
        return False
    # The two rows must have distinct footprints. Never infer a gap just
    # from the projected XY of vertically aligned faces of a tower.
    for i, obj in enumerate(items):
        x,y,w,h = obj['bbox_px']
        if (obj.get('confidence',0) < .75 or not obj.get('xy_mm')
                or min(x,y,640-x-w,480-y-h) < 4 or not 95 <= w <= 228
                or not 105 <= h <= 240 or not .85*w <= h <= 1.5*w
                or (not obj.get('reachable') and obj.get('reason') != '相邻积木过近')):
            return False
        for other in items[:i]:
            a,b,c,d = other['bbox_px']
            dx = abs(x+w/2-a-c/2)
            u,v = np.subtract(obj['xy_mm'],other['xy_mm'])
            if hypot(u,v) < 1.2*cfg['cube']:
                return False
            if dx >= .62*max(w,c) and abs(u) >= cfg['cube']:
                continue
            gap = max(y-b-d, b-y-h)
            if (gap < -.10*min(h,d) or abs(v) < 1.6*cfg['cube'] or (y-b)*v >= 0
                    or dx < .40*min(w,c)):
                return False

    # Check each box against the calibrated one-cube envelope AND look
    # for a real top/front edge across its middle, including printed tops.
    from .height_projection import levels
    try:
        mat = find_mat(im,cfg)
    except ValueError:
        return False
    projection = four_projection(cfg)
    for obj in items:
        x,y,w,h = obj['bbox_px']
        u,v = obj['xy_mm']
        front = levels(mat,[u,v],projection)
        back = levels(mat,[u,v+cfg['cube']],projection)
        if (front is None or back is None or abs(y+h-front[0,1]) > 26
                or abs(y-back[1,1]) > 26 or abs(x+w/2-front[1,0]) > .22*w):
            return False
        seam = round(float(front[1,1]))
        lo,hi = max(y+int(.35*h),seam-22),min(y+int(.67*h),seam+22)
        if lo >= hi:
            return False
        band = im[lo-3:hi+3,x+w//4:x+3*w//4].astype(np.int16)
        contrast = np.max(np.abs(band[6:]-band[:-6]),axis=2)
        if not np.any(np.median(contrast,axis=1) >= 35):
            return False
    return True


def visible_far_border(im, mat, base, projection):
    """A projected four-high column cannot cover a clearly visible mat ridge."""
    from .height_projection import levels
    column = levels(mat,base,projection)
    if column is None or column[4,1] >= 0:
        return False
    # Sample across the projected column, along the actual curved mat edge.
    xs = np.linspace(base[0]-10,base[0]+10,51)
    uv = np.rint(mat.pixels(np.column_stack((xs,np.full_like(xs,mat.half))))).astype(int)
    x,y = uv.T
    if min(x)<0 or max(x)>=640 or min(y)<6 or max(y)>=474:
        return False
    gray = cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
    ridge = np.minimum.reduce([gray[y+i,x] for i in range(-2,3)])
    light = np.minimum(gray[y-6,x],gray[y+6,x])
    return np.mean((light>145) & (ridge<110) & (light.astype(int)-ridge>55)) >= .85


def floor_pair(im, data, cfg, anchor):
    """Resolve nearly touching image boxes using two separate horizontal tops."""
    items = data.get('detections', [])
    if (len(items) != 2 or cfg['cube'] != 29 or not data.get('outline')
            or data.get('error') or not (data.get('pose') or {}).get('ok')):
        return False
    back,front = sorted(items,key=lambda o:o['bbox_px'][1])
    for obj in items:
        x,y,w,h = obj['bbox_px']
        if (not obj.get('reachable') or not obj.get('xy_mm') or obj['confidence'] < .85
                or min(x,y,640-x-w,480-y-h) < 4 or not 100 <= w <= 228
                or not .85*w <= h <= 1.35*w):
            return False
    x,y,w,h = back['bbox_px']
    a,b,c,d = front['bbox_px']
    if (b-y-h < -.10*min(h,d) or c < 1.15*w
            or back['xy_mm'][1]-front['xy_mm'][1] < 50):
        return False
    from .height_projection import seam_base, check_height
    mat = find_mat(im,cfg)
    projection = four_projection(cfg)
    if anchor:
        cx,seam,upper,middle = anchor
        base = seam_base(mat,[cx,seam],projection)
        error = check_height(mat,base,projection,[seam,middle,upper]) if base else None
        if error is None or (error <= 18 and not visible_far_border(im,mat,base,projection)):
            return False
    for obj in items:
        x,y,w,h = obj['bbox_px']
        hsv = cv2.cvtColor(im[y:y+h,x:x+w],cv2.COLOR_BGR2HSV)
        mask = ((hsv[:,:,1]>90) & (hsv[:,:,2]>100)).astype(np.uint8)
        contours = cv2.findContours(mask,cv2.RETR_EXTERNAL,cv2.CHAIN_APPROX_SIMPLE)[-2]
        if not contours:
            return False
        face = max(contours,key=cv2.contourArea)
        quad = cv2.approxPolyDP(face,.04*cv2.arcLength(face,True),True)
        if (len(quad)!=4 or not cv2.isContourConvex(quad)
                or not .20 <= cv2.contourArea(face)/(w*h) <= .50):
            return False
        u,v = quad.reshape(4,2).mean(axis=0)
        if not (.35*w <= u <= .65*w and .18*h <= v <= .42*h):
            return False
        # seam_base uses the front edge. At the centre of a top face remove
        # that half-cube offset and compare to the independently located box.
        point = seam_base(mat,[x+u,y+v],projection)
        if not point or hypot(point[0]-obj['xy_mm'][0],
                              point[1]-cfg['cube']/2-obj['xy_mm'][1]) > 8:
            return False
    return True


class Stack:
    def __init__(self):
        self.samples = deque(maxlen=5)
        self.single_points = deque(maxlen=5)
        self.offset = 0
        self.anchor = None
        self.last = 0

    def observe(self, im, data, cfg, stamp, detector=None):
        anchor = stack_anchor(im, data['detections']) if data.get('outline') else None
        if ((not anchor and (separate_cubes(data, cfg) or staggered_rows(im,data,cfg)))
                or floor_pair(im,data,cfg,anchor)):
            self.samples.clear()
            self.single_points.clear()
            self.anchor = None
            self.offset = 0
            return dict(raw=1, layers=1, ready=False, blocked=False,
                        reason='多块平铺，请使用单次或连续分拣')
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
            projection = four_projection(cfg)
            preview = seam_base(mat,[cx,seam],projection)
            if preview is not None:
                info['preview_xy'] = preview
                info['preview_error'] = check_height(mat,preview,projection,[seam,middle,upper])
                if info['preview_error'] is not None and info['preview_error'] > 18:
                    info.update(ready=False, blocked=True,
                                reason='四层接缝与标定高度不符，仅预览')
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
        initial_layers = n
        gray = cv2.cvtColor(im,cv2.COLOR_BGR2GRAY)
        # Reject side occlusions even when the object itself is stationary.
        obstructed = any(np.mean(gray[60:310,x:x+55]<140)>.25 for x in (60,420))
        tall = (np.mean(gray[40:90,207:310]<140)>.8 and
                np.mean(gray[250:310,245:330]<140)>.8)
        if obstructed and (tall or n in (2,3,4)):
            # 多块平铺（框之间没有上下重叠）不算堆叠，交给普通分拣流程。
            def _stacked_pair(boxes):
                for i in range(len(boxes)):
                    for j in range(i+1,len(boxes)):
                        a, b = boxes[i]['bbox_px'], boxes[j]['bbox_px']
                        acx, bcx = a[0]+a[2]/2, b[0]+b[2]/2
                        overlap = min(a[1]+a[3], b[1]+b[3]) - max(a[1], b[1])
                        if abs(acx-bcx) < min(a[2], b[2])*.6 and overlap > min(a[3], b[3])*.5:
                            return True
                return False
            boxes = [o for o in (data.get('detections') or []) if o.get('confidence', 0) >= .5]
            if len(boxes) >= 2 and not _stacked_pair(boxes):
                return dict(raw=1,layers=1,ready=False)
            self.samples.clear()
            self.single_points.clear()
            return dict(raw='unknown',layers='unknown',blocked=True,ready=False,
                        reason='取件区有遮挡，请保持区域清空')
        profile = tall_profile(im,n,data['detections']) if data.get('outline') and n!=1 else None
        clipped = None
        if n in (3,4) and not self.anchor and (not profile or profile[0]==3):
            clipped = clipped_battery(im)
            if clipped:
                profile = clipped[0]
                if not data.get('outline'):
                    data['stack_top'] = clipped[1]
        corroborated = bool(profile and profile[0] == 4 and self.anchor and abs(profile[1]-self.anchor[1]) < 12)
        if self.anchor:
            _, seam, upper, middle = self.anchor
            profile = (4, seam, middle)
        if profile:
            n = profile[0]
            if n == 2 and profile[1] > 305:
                rim = blue_base_seam(im, None, 295)
                if rim is not None and profile[1]-rim > 15:
                    self.samples.clear()
                    self.single_points.clear()
                    return dict(raw=n,layers='unknown',ready=False,blocked=True,
                                reason='底块图案与蓝色接缝冲突，等待复核')
        if tall and n==1:
            n = 'unknown'
        # 单块场景：只有高度粗估、没有任何接缝证据时按 1 层处理，
        # 避免阴影/反光把单独一块积木误判成 2 层。
        if (n == 'unknown' and not tall and not profile and len(data.get('detections') or []) == 1
                and getattr(self, 'single_guard', True)):
            n = 1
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
                icon = apple_match(im) if n==4 else 0
                # Include a narrow margin under the seam, keeping the box
                # validation relative to the measured face, not the margin.
                margin = 26 if n == 4 and self.anchor and icon >= .88 else 0
                shift = dx if margin else 0
                if shift:
                    crop = cv2.warpAffine(crop,np.float32([[1,0,shift],[0,1,0]]),(640,480),
                                          borderValue=(190,190,190))
                crop[cut+margin:] = 175
                expected_x = 285 if n==2 else 267
                if n == 3 and initial_layers == 4 and not self.anchor:
                    expected_x = 285
                candidates = [(label,score,box) for label,score,raw_box in detector.predict(crop)
                              for box in [[raw_box[0]-shift,*raw_box[1:]]]
                              if (score>=.70 or icon>=.88) and box[1]<={2:125,3:30,4:6}[n]
                              and 145<=box[2]<=274 and abs(box[0]+box[2]/2-expected_x)<(48 if n==4 else 40)
                              and abs(box[1]+box[3]-cut)<26]
                boxes = []
                if not candidates and n==2 and 250<cut<310:
                    # The detector returns boxes in 640x480 coordinates even
                    # for a square crop. Restore both axes before validation.
                    zoom = im[:380,112:492].copy()
                    zoom[cut:] = 175
                    for label,score,(u,v,w,h) in detector.predict(zoom):
                        box = [112+round(u*380/640),round(v*380/480),
                               round(w*380/640),round(h*380/480)]
                        x,y,w,h = box
                        if (label=='hazardous' and score>=.85 and 140<=w<=195
                                and 170<=h<=245 and abs(x+w/2-300)<24
                                and abs(y+h-cut)<14 and 45<=y<=120):
                            candidates.append((label,score,box))
                if len(candidates)==1 and (not margin or candidates[0][0]=='kitchen'):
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
            if n == 3 and profile and len(boxes) <= 1:
                battery = clipped[1] if clipped else red_battery_top(im,profile)
                if battery:
                    data['stack_top'] = battery
                    target = battery['class_id']
        self.single_points.append(point)
        self.samples.append((n,target))
        stable = len(self.samples)==5 and sum(a==n for a,_ in self.samples)>=4
        info = dict(raw=n, layers=n if stable else 'unknown', ready=False, blocked=bool(tall),
                    reason='等待层数稳定')
        if data.get('stack_top'):
            info['detection'] = data['stack_top']
        if data.get('error') or not data.get('outline'):
            return dict(info, blocked=True, reason=data.get('error') or '等待白框定位')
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
            # The camera geometry stays the same after lifting the fourth cube.
            near_stack = self.anchor or (n == 3 and (305 <= profile[1] <= 325 or
                         (clipped and 290 <= profile[1] <= 305 and cfg.get('empty_view_px'))))
            residual = check_height(mat,xy,four_projection(cfg) if near_stack else cfg,seams)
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


def run_stack(ws,ctrl,red_once=False,gesture=False,unified=False):
    from .grip_check import EmptyGrip
    missed = None
    from .gesture_sort import ConfirmContinue
    session_start = time.monotonic()
    previous = None
    retried = False
    while True:
        ws.verify(ctrl,ws.cfg.get('settled_observe',ws.cfg['observe']),3)
        start = time.monotonic()
        ws.phase = '自动识别当前层数与顶层'
        anchor = None
        seen = set()
        last_stamp = None
        reason = '没有收到新的识别画面'
        first = None
        count = 0
        empty = 0
        while True:
            ws.check(ctrl)
            now = time.monotonic()
            if gesture:
                from .gesture_sort import check_page, isolated_stack
                check_page(ws)
            gap = getattr(ws, 'last_poll_gap', 0)
            if now-ws.last_poll>3 or (isinstance(gap,(int,float)) and gap>session_start):
                raise ConfirmContinue('页面已断开，停止逐层分拣。请恢复自动刷新并核对夹爪和剩余积木')
            if now-(last_stamp if last_stamp is not None else start)>8:
                raise ConfirmContinue('8 秒未收到新的识别帧，已停止。请检查摄像头和代理连接')
            if now-start>30:
                raise ConfirmContinue('等待 30 秒后已停止。'+reason+'。请核对夹爪、积木位置和识别类别')
            stamp, view = ws.snapshot
            item = view.get('stack',{})
            fresh = stamp>start and 0<=now-stamp<1.6
            if (fresh and view.get('frame_id') is not None and view['frame_id'] not in seen
                    and (last_stamp is None or stamp>last_stamp)):
                if last_stamp is not None and stamp-last_stamp >= 1.6:
                    anchor,count,empty = None,0,0
                last_stamp = stamp
                seen.add(view.get('frame_id'))
                valid = (view.get('outline') and not view.get('error')
                         and item.get('steady',False))
                if gesture and previous is None and valid and not isolated_stack(view):
                    return
                if unified:
                    from .gesture_sort import isolated_stack
                    from .guards import require_pose
                    if valid:
                        require_pose(view.get('pose'))
                if valid and item.get('ready') and (not (gesture or unified) or isolated_stack(view)):
                    empty = 0
                    if not anchor or not matches(anchor,item):
                        anchor,first,count = item,stamp,0
                    count += 1
                    ws.phase = '正在核对 %d 层 · 等待画面稳定' % item['layers']
                    reason = '层数、类别或抓取点未能持续稳定'
                    repeat = bool(previous and matches(previous,item))
                    if missed and not matches(missed,item):
                        anchor,count = None,0
                        reason = '空夹后未确认原顶块，请核对层数和位置'
                        ws.phase = reason
                        ctrl._wait(.1)
                        continue
                    if previous and not repeat and (item['layers'] != previous['layers']-1 or
                                     np.linalg.norm(np.subtract(item['xy_mm'],previous['xy_mm'])) > 8):
                        ws.phase = '等待原堆减少一层，位置或高度异常时暂停'
                        reason = ws.phase
                    elif count>=5 and stamp-first>=2:
                        if repeat and retried:
                            raise ConfirmContinue('逐层抓取重试后，原顶块仍在')
                        if red_once and (item['layers'] != 3 or item['top'] != 'hazardous'
                                or hypot(item['xy_mm'][0]-1.6,item['xy_mm'][1]-232.5)>4):
                            raise ValueError('三层红块测试目标不符')
                        path = trajectory(*item['xy_mm'],item['layers'],ws.cfg)
                        if not path:
                            raise ValueError('顶层轨迹不可达')
                        ws.check(ctrl)
                        try:
                            ws.cycle(ctrl,dict(item,class_id=item['top']),path)
                            if red_once:
                                return
                        except EmptyGrip:
                            if red_once:
                                raise ValueError('测试抓取未夹住积木')
                            if repeat or missed:
                                raise ConfirmContinue('连续两次未夹住积木，已停止。是否继续抓取？')
                            missed = item
                            ws.phase = '空夹，重新定位原顶块 · 重抓 1/1'
                            break
                        except SceneChanged:
                            anchor,count = None,0
                            ws.phase = '目标变化，自动重新识别'
                            reason = '下探前目标持续变化'
                            continue
                        if previous and item['layers']==previous['layers']-1:
                            ctrl.auto_cycles += 1
                        retried = bool(repeat or missed)
                        missed = None
                        previous = item
                        break
                else:
                    anchor,count = None,0
                    if (valid and previous and previous['layers']==1 and not item.get('blocked') and item.get('raw')=='unknown'
                            and not view.get('preview') and not view.get('review_error')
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
                        reason = view.get('error') or item.get('reason') or '请检查白框和周围遮挡'
                        ws.phase = reason
            elif not fresh or view.get('frame_id') is None or view.get('error') or not item.get('steady'):
                anchor,count,empty = None,0,0
            ctrl._wait(.1)
