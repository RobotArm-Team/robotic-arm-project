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
        assert frame('recyclable', .697, 0) is None
    assert frame('recyclable', .697, 50) is None
    assert frame('recyclable', .697, 50) == 'recyclable'
    assert frame('other', .393, 50) is None
    assert frame('recyclable', .697, 50) == 'recyclable'
    assert not confirmed_view(dict(detections=[]), history)['detections']
