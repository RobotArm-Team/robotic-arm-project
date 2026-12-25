import numpy as np
from src.control.white_sort.review import Review

def test_review_preview_only():
    review = Review()
    class Fake:
        calls = 0
        def predict(self, image):
            self.calls += 1
            return [('other', .8, [20,20,80,80])]
    detector = Fake()
    def run(t, label=None):
        raw = [dict(class_id=label, confidence=.52, bbox_px=[20,20,80,80])] if label else []
        view = dict(outline=[1], stack=dict(steady=True), _obstacles=raw, detections=[])
        review.update(view,np.zeros((10,10,3),np.uint8),b'jpg',detector,t)
        assert not view['detections'] and 'class_id' not in view
        assert view['review']['jpeg']=='anBn'
        return view
    run(1,'other')
    run(1.3,'other')
    assert run(1.6,'other')['preview']['votes']==3
    assert run(2,'kitchen')['review']['issue']=='类别波动'
    assert run(2.3)['preview']['source']=='previous'
    assert run(2.6)['preview']['source']=='retry'
    assert 'preview' not in run(3)
    assert detector.calls==1


def test_live_feedback_does_not_retry_inference():
    review = Review()
    for t in range(3):
        view = dict(outline=[1], stack=dict(steady=True), _obstacles=[], detections=[])
        review.update(view, None, b'jpg', None, t, allow_retry=False)
        assert view['review']['candidates'] == []
        assert 'preview' not in view
