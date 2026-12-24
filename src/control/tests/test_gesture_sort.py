from unittest.mock import Mock

import pytest

from src.control.white_sort import gesture_sort as flow


@pytest.mark.parametrize('blocked,success,attempts', [(True,False,0),(False,False,2),(False,True,2)])
def test_replan_and_retry_budget(monkeypatch, blocked, success, attempts):
    ws, ctrl = Mock(), Mock(auto_cycles=0,current='white_once')
    ws.agent.ANY_BINS = {'other': []}
    ws.agent.SORT_LABELS = {'other':'其他'}
    def frame(x):
        obj = dict(class_id='other',xy_mm=[x,240],reachable=not blocked,reason='相邻积木过近')
        return dict(stack={'steady':True},outline=[[1,1]],detections=[obj],_obstacles=[obj])
    empty = dict(stack={'steady':True},outline=[[1,1]],detections=[],_obstacles=[])
    feeds = [[frame(0)]*3,[frame(1)]*3,[frame(2)]*3,[empty if success else frame(2)]*3]
    monkeypatch.setattr(flow,'frames',lambda *_a,**_k: iter(feeds.pop(0)))
    if success:
        flow.run_flat(ws,ctrl)
    else:
        with pytest.raises(flow.ConfirmContinue):
            flow.run_flat(ws,ctrl)
    assert ws.cycle.call_count == attempts
    assert ctrl.auto_cycles == int(success)
    if attempts:
        assert ws.cycle.call_args.args[1]['xy_mm']==[2,240]
    else:
        assert ws.flat_path.call_count == 6


def test_continuous_sort_waits_and_reacquires(monkeypatch):
    ws, ctrl = Mock(), Mock(auto_cycles=0)
    ws.agent.ANY_BINS = {'other': []}
    ws.agent.SORT_LABELS = {'other': '其他'}
    target = dict(class_id='other', reachable=True, xy_mm=[0, 240])
    empty = dict(outline=[1], stack=dict(steady=True), _obstacles=[], detections=[])
    full = dict(empty, detections=[target], _obstacles=[target])

    def feed(ws, ctrl, warmup=False):
        if ctrl.auto_cycles == 11:
            raise InterruptedError
        yield from [empty]*100
        yield from [full]*3

    monkeypatch.setattr(flow, 'handoff', Mock())
    monkeypatch.setattr(flow, 'frames', feed)
    with pytest.raises(InterruptedError):
        flow.run_gesture(ws, ctrl)
    assert ws.cycle.call_count == ctrl.auto_cycles == 11


def test_slow_first_result_and_frozen_camera(monkeypatch):
    ws = Mock(last_poll=100, last_poll_gap=0, gesture_connected=1)
    ws.snapshot = 0, {}
    clock = iter([10, 16, 16, 17, 17, 22, 22])
    monkeypatch.setattr(flow, 'time', Mock(monotonic=lambda: next(clock)))
    ctrl = Mock()
    ctrl._wait.side_effect = lambda _: setattr(ws, 'snapshot', (16.8, {'frame_id': '42'}))
    frames = flow.frames(ws, ctrl, warmup=True)
    assert next(frames)['frame_id'] == '42'
    with pytest.raises(ValueError, match='未更新'):
        next(frames)


def test_release_timeout_prevents_open_or_move():
    ws = Mock()
    ws.agent.release_gesture_camera.side_effect = RuntimeError
    with pytest.raises(RuntimeError):
        flow.handoff(ws, Mock())
    ws.agent.vision_start.assert_not_called()
    ws.observe_pose.assert_not_called()


def test_reconnecting_does_not_restart_after_poll_gap():
    ws = Mock(last_poll=flow.time.monotonic(), last_poll_gap=20, gesture_connected=10)
    with pytest.raises(ValueError, match='断开'):
        flow.check_page(ws)
