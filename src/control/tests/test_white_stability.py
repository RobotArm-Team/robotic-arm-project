from src.control.white_sort import confirmed_view


def test_corner_and_class_changes():
    history = []

    def frame(label, score, x):
        item = dict(class_id=label, confidence=score, bbox_px=[x, 300, 95, 165],
                    xy_mm=[-61, 200], reachable=score >= .55)
        result = confirmed_view(dict(item, detections=[item]), history)
        assert result['_obstacles'] == [item]
        return result.get('class_id')

    for _ in range(4):
        assert frame('other', .393, 0) is None
        assert frame('recyclable', .697, 0) == (None if _ == 0 else 'recyclable')
    history.clear()
    assert frame('recyclable', .697, 50) is None
    assert frame('recyclable', .697, 50) == 'recyclable'
    assert frame('other', .393, 50) is None
    assert frame('recyclable', .697, 50) == 'recyclable'
    assert not confirmed_view(dict(detections=[]), history)['detections']


def test_top_edge_preview_and_obstacles():
    history = []
    block = dict(class_id='recyclable', confidence=.605, bbox_px=[405, 0, 140, 74],
                 xy_mm=[59.9, 315.3], reachable=True)
    sliver = dict(class_id='other', confidence=.42, bbox_px=[0, 0, 39, 320],
                  xy_mm=[52, 305], reachable=False)
    def frame():
        return confirmed_view(dict(detections=[dict(block), sliver]), history)
    assert not frame()['detections']
    block['confidence'] = .52
    result = frame()
    assert len(result['detections']) == 1 and not result['reachable']
    assert result['_obstacles'][1] == sliver
    block['confidence'] = .79
    assert not frame()['reachable']
    assert frame()['reachable']
    block.update(reachable=False, reason='blocked')
    assert frame()['reason'] == 'blocked'
