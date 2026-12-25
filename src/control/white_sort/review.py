"""Display-only evidence. Never feed preview boxes back to motion or removal checks."""
from collections import Counter
import base64
import cv2


class Review:
    def __init__(self):
        self.frames = []
        self.retry_at = 0

    def update(self, view, image, jpeg, detector, now, *, allow_retry=True):
        if not view.get('outline') or view.get('error') or not view.get('stack', {}).get('steady'):
            self.frames.clear()
            return
        raw = view['_obstacles']
        if self.frames and now-self.frames[-1][0] >= 1.2:
            self.frames.clear()
        frames = [f for t,f in self.frames if now-t < 3]
        self.frames = ([(t,f) for t,f in self.frames if now-t < 3] + [(now, raw)])[-5:]
        preview = None
        issue = None
        if not view['detections']:
            for item in sorted(raw, key=lambda i: -i['confidence']):
                if item['confidence'] < .35:
                    continue
                x,y,w,h = item['bbox_px']
                def nearby(b):
                    a,c,d,e = b['bbox_px']
                    return abs(a+d/2-x-w/2)<22 and abs(c+e/2-y-h/2)<22
                votes = Counter([item['class_id']])
                for frame in frames[-4:]:
                    match = max((b for b in frame if nearby(b)), key=lambda b:b['confidence'], default=None)
                    if match:
                        votes[match['class_id']] += 1
                issue = '类别波动' if len(votes)>1 else '候选待确认'
                label, count = votes.most_common(1)[0]
                preview = dict(item, votes=votes[item['class_id']], source='candidate')
                if count >= 3 and label != item['class_id']:
                    preview.update(class_id=label, votes=count)
                    preview.pop('confidence')
                break
            if not raw and frames:
                if frames[-1]:
                    preview = dict(max(frames[-1],key=lambda i:i['confidence']),source='previous')
                    issue = '短暂丢失'
                elif allow_retry and now >= self.retry_at:
                    self.retry_at = now + 3
                    enhanced = cv2.convertScaleAbs(image, alpha=1.22, beta=10)
                    best = max(detector.predict(enhanced), key=lambda b:b[1], default=None)
                    if best:
                        cls,score,box = best
                        preview = dict(class_id=cls, confidence=score, bbox_px=box, source='retry')
                        issue = '增亮复查'
        if preview:
            view['preview'] = {k:preview[k] for k in ('class_id','confidence','bbox_px','source','votes') if k in preview}
        view['review'] = dict(issue=issue, candidates=raw, jpeg=base64.b64encode(jpeg).decode('ascii'))
