from unittest.mock import Mock
import pytest

from src.control.white_sort import Workspace
from src.control.white_sort import gesture_sort as flow
from src.control.white_sort.detector import neighbor_blocks


def test_neighbor_direction_and_uncertainty():
    cfg = dict(cube=29)
    def cube(x,y):
        return dict(xy_mm=[x,y], bbox_px=[100,100,145,160], confidence=.92)
    assert not neighbor_blocks(cube(0,220),cube(0,262),cfg)
    assert neighbor_blocks(cube(0,220),cube(42,220),cfg)
    assert neighbor_blocks(cube(0,220),dict(cube(0,262),confidence=.5),cfg)
    a,b = cube(-36.6,223.1),cube(-10.1,251.9)
    assert neighbor_blocks(a,b,cfg) and neighbor_blocks(b,a,cfg)


def test_removal_reuses_only_two_confirmations(monkeypatch):
    target = dict(xy_mm=[0, 220])
    nxt = dict(xy_mm=[0, 270], reachable=True, class_id='other')
    view = dict(nxt, outline=[1], stack={'steady': True}, _obstacles=[nxt])
    monkeypatch.setattr(flow, 'frames', lambda *_: iter([view]*3))
    seed = flow.verify_removal(Mock(), Mock(), target)
    assert seed[2] == 2
    assert seed[1]['xy_mm'] == nxt['xy_mm']
    monkeypatch.setattr(flow, 'frames', lambda *_: iter([view, view, dict(view, reachable=False)]))
    assert flow.verify_removal(Mock(), Mock(), target) is None


def test_one_calibrated_return_per_pick():
    ws = Workspace(Mock(DRY_RUN=True))
    ws.agent.ANY_BINS = {'other': [25, 55, 35, 40, 90]}
    ws.agent.SORT_LABELS = {'other': '其他'}
    ws.agent.GCONTROL.enabled = ws.agent.VCONTROL.enabled = False
    ctrl = Mock(current='white_auto')
    ctrl._stop.is_set.return_value = False
    ws.move = Mock()
    ws.clamp = Mock()
    item = dict(xy_mm=[0, 240], reachable=True, class_id='other')
    import numpy as np
    import cv2
    ws.agent.vision_frame.return_value = cv2.imencode('.jpg',np.zeros((480,640,3),np.uint8))[1].tobytes()
    stamp = flow.time.monotonic()
    ws.snapshot = stamp, dict(item, detections=[item], stack={'steady': True}, outline=[[1,1]])
    ws.last_scene = stamp, np.zeros((60,80,3),np.uint8)
    ws.cycle(ctrl, item)
    poses = [call.args[1] for call in ws.move.call_args_list]
    assert poses[-2:] == [[85,126,2,1,90], [86,128,2,1,90]]
    assert poses.count([85,126,2,1,90]) == 1


@pytest.mark.parametrize('errors', [[None], ['偏移', None], ['偏移', '遮挡']])
def test_view_retries_only_once_and_never_undoes_compensation(errors):
    ws = Workspace(Mock(DRY_RUN=False, StopRequested=InterruptedError))
    ws.check = Mock()
    ws.move = Mock()
    ws.check_view = Mock(side_effect=errors)
    ctrl = Mock()
    if errors[-1]:
        with pytest.raises(ValueError, match='观察位复核失败'):
            ws.run(ctrl, 'white_view')
    else:
        ws.run(ctrl, 'white_view')
    assert [c.args[1][1] for c in ws.move.call_args_list] == [126,128]*len(errors)

@pytest.mark.parametrize("far,confidence,allowed", [
    ([11,271.1], .92, True), ([11,271.1], .6, False),
    ([22,243.5], .95, False), ([0,265], .93, False)])
def test_near_side_plan(far, confidence, allowed):
    import json
    from pathlib import Path
    from src.control.white_sort.detector import check_neighbors
    cfg = json.loads((Path(flow.__file__).parent/'calibration.json').read_text('utf8'))
    red = dict(class_id='hazardous', xy_mm=[-19.6,243.5], reachable=True,
               bbox_px=[133,154,176,192], confidence=.95)
    blue = dict(class_id='recyclable', xy_mm=far, reachable=True,
                bbox_px=[248,70,178,177], confidence=confidence)
    ws = Mock(cfg=cfg)
    ws.agent.ANY_BINS = {'hazardous','recyclable'}
    ws.flat_path = lambda obj: Workspace.flat_path(ws,obj)
    view = dict(detections=[blue,red])
    assert flow.candidate(ws,view) is red
    check_neighbors(view['detections'],cfg)
    assert red['reachable'] is allowed
    assert not blue['reachable']
    if allowed:
        assert red['near_offset_mm'] == 12
        assert ws.flat_path(red)['pick'] != ws.flat_path(dict(red,near_offset_mm=0))['pick']
