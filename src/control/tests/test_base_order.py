from unittest.mock import Mock
import pytest
from src.control.white_sort import confirmed_view, gesture_sort as flow


def cube(cls, x, y, confidence):
    return dict(class_id=cls, xy_mm=[x, y], confidence=confidence,
                bbox_px=[150, 140, 120, 145], reachable=True)


def setup_scene():
    ws = Mock()
    ws.agent.ANY_BINS = ws.agent.SORT_LABELS = {k:k for k in ('other','kitchen','hazardous','recyclable')}
    far = cube('other', 0, 315, .99)
    side = cube('hazardous', -65, 230, .95)
    near = cube('kitchen', 0, 235, .80)
    near['near_offset_mm'] = 12
    return ws, [far, side, near]


def test_preview_and_selection_use_radius_not_y_or_confidence():
    ws, items = setup_scene()
    far, side, near = items
    view = confirmed_view(dict(detections=items), [items])
    assert view['class_id'] == near['class_id']
    assert flow.candidate(ws, view, far)['class_id'] == near['class_id']
    ws.flat_path.side_effect = lambda obj: obj['class_id'] != 'kitchen'
    assert flow.candidate(ws, view)['class_id'] == side['class_id']
    view['detections'][1].update(reachable=False,reason='相邻积木过近')
    assert flow.candidate(ws, view)['class_id'] == far['class_id']


@pytest.mark.parametrize('gesture', [False,True])
def test_continuous_reorders_after_each_removal(monkeypatch, gesture):
    ws, items = setup_scene()
    ctrl = Mock(auto_cycles=0)
    picked = []
    class Finished(Exception):
        pass
    def frames(*args, **kwargs):
        if not items:
            raise Finished()
        scene = dict(outline=[[1,1]], pose=dict(ok=True),stack=dict(steady=True,layers=1),
                     detections=items,_obstacles=items)
        return iter([scene]*3)
    def cycle(ctrl, obj):
        picked.append(obj['class_id'])
        items.remove(obj)
        if len(picked)==1:
            items.append(cube('recyclable', 12, 212, .81))
    ws.cycle.side_effect = cycle
    monkeypatch.setattr(flow,'frames',frames)
    monkeypatch.setattr(flow,'verify_removal',lambda *args: None)
    with pytest.raises(Finished):
        flow.run_flat(ws,ctrl,auto=True,gesture=gesture)
    assert picked == ['kitchen','recyclable','hazardous','other']
    assert ctrl.auto_cycles == 4

@pytest.mark.parametrize('clears', [False, True])
def test_blue_before_red_even_if_blue_temporarily_blocked(monkeypatch, clears):
    ws, _ = setup_scene()
    ctrl = Mock(auto_cycles=9)
    blue = cube('recyclable', -7.2, 233, .94)
    red = cube('hazardous', -42.6, 289.5, .99)
    blocked = dict(blue, reachable=False, reason='相邻积木过近')
    def frame(item):
        return dict(outline=[[1,1]],pose=dict(ok=True),stack=dict(steady=True,layers=1),
                    detections=[red,item],_obstacles=[red,item])
    assert confirmed_view(frame(blocked), [[red,blocked]])['class_id'] == 'recyclable'
    batches = [[frame(blocked)]*3, [frame(blue if clears else blocked)]*3]
    monkeypatch.setattr(flow,'frames',lambda *args, **kwargs: iter(batches.pop(0)))
    monkeypatch.setattr(flow,'verify_removal',lambda *args: None)
    if clears:
        flow.run_flat(ws,ctrl,auto=True)
        ws.cycle.assert_called_once_with(ctrl,blue)
    else:
        with pytest.raises(flow.ConfirmContinue,match='相邻积木过近'):
            flow.run_flat(ws,ctrl,auto=True)
        ws.cycle.assert_not_called()
    assert all(call.args[0]['class_id'] != 'hazardous' for call in ws.flat_path.call_args_list)


def test_partial_cross_can_only_diagnose_drift(monkeypatch):
    import cv2
    import numpy as np
    from pathlib import Path
    from src.control.white_sort.geometry import find_mat
    from src.control.white_sort.guards import alignment, require_pose
    from src.control.white_sort.detector import config
    path = Path(__file__).parent / 'fixtures' / 'blue-near-red-far.jpg'
    im = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    cfg = config()
    with pytest.raises(ValueError,match='中心十字'):
        find_mat(im,cfg)
    # Partial evidence must not authorize a pick inside the new 50 px limit.
    with pytest.raises(ValueError,match='中心十字'):
        find_mat(im,cfg,diagnose_drift=True)
    # Replay this historical frame with its original diagnostic window.
    from src.control.white_sort import guards
    monkeypatch.setattr(guards, 'LIMIT', 29.)
    monkeypatch.setattr(guards, 'RETURN_LIMIT', 31.)
    mat = find_mat(im,cfg,diagnose_drift=True)
    with pytest.raises(ValueError,match='偏离观察位'):
        require_pose(alignment(mat.corners,cfg))
    for a,b in [(slice(180,215),slice(300,315)),(slice(220,235),slice(349,375))]:
        hidden = im.copy()
        hidden[a,b] = 210
        with pytest.raises(ValueError,match='中心十字'):
            find_mat(hidden,cfg,diagnose_drift=True)
