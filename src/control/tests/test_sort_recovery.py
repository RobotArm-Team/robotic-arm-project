import time
from unittest.mock import Mock, patch

import pytest

from src.control.white_sort import Workspace, sort_recovery


def test_far_cube_uses_checked_path_only_when_isolated():
    ws = Workspace(Mock())
    obj = dict(xy_mm=[-47,307.8], class_id='recyclable', confidence=.904,
               bbox_px=[70,20,144,146],reachable=True)
    assert not ws.flat_path(obj)
    for isolated in (False, True):
        item = obj.copy()
        data = dict(detections=[item] if isolated else [item,obj.copy()],
                    stack=dict(raw=1,layers=1,steady=True))
        sort_recovery.preview_paths(ws,data)
        assert item['reachable'] == isolated
        if isolated:
            assert 12 <= item['forward_mm'] < 15
            assert ws.flat_path(item)


@pytest.mark.parametrize('case', ['ok','shift','closed','large','stale','offline'])
def test_return_only_on_confirmed_small_drift(case):
    ws = Workspace(Mock(DRY_RUN=False))
    ctrl = Mock()
    now = time.monotonic()
    ws.check = Mock()
    ws.observe_pose = Mock()
    ws.last_poll = now if case!='offline' else now-5
    ws.align_started = now
    ws.snapshot = (now-3 if case=='stale' else now,
                   dict(pose=dict(ok=case=='ok'),outline=[[1,2]],stack=dict(steady=True)))
    ctrl._ensure_arm.return_value.Arm_serial_servo_read.side_effect = [
        85,128,2,1,89,110 if case=='closed' else 59]
    frames = [dict(ok=False,error_px=40 if case=='large' else 28)] * 3
    with patch.object(sort_recovery,'measure',return_value=frames):
        if case in ('ok','shift'):
            sort_recovery.prepare_view(ws,ctrl)
        else:
            with pytest.raises(ValueError):
                sort_recovery.prepare_view(ws,ctrl)
    if case=='shift':
        ws.observe_pose.assert_called_once_with(ctrl,compensate=True)
        assert ws.snapshot == (0,{})
    else:
        ws.observe_pose.assert_not_called()
