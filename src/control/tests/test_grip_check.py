from unittest.mock import Mock, patch

import pytest

from src.control.white_sort import gesture_sort, stack
from src.control.white_sort.detector import config
from src.control.white_sort.grip_check import EmptyGrip, confirm_lift


def rig(values):
    ws = Mock(cfg=config())
    ws.agent.DRY_RUN = False
    ctrl = Mock(auto_cycles=0, current='white_auto')
    ctrl._ensure_arm.return_value.Arm_serial_servo_read.side_effect = values
    return ws, ctrl


def test_empty_returns_without_bin_and_clears_snapshot():
    ws, ctrl = rig([149,149,150,150,149,150,149])
    high = [90,80,60,50,90]
    with pytest.raises(EmptyGrip):
        confirm_lift(ws,ctrl,high,None)
    ws.clamp.assert_called_once_with(ctrl,False)
    ws.move.assert_called_once_with(ctrl,high,1350)
    ws.observe_pose.assert_called_once()
    assert ws.snapshot == (0,{}) and ctrl.auto_cycles==0


@pytest.mark.parametrize('reading', [None, 110, 151, 149])
def test_unknown_feedback_never_transfers_or_opens(reading):
    ws,ctrl = rig([reading]*14)
    with pytest.raises(ValueError):
        confirm_lift(ws,ctrl,[],None)
    ws.clamp.assert_not_called()
    ws.move.assert_not_called()


def test_held():
    ws,ctrl = rig([148]*7)
    confirm_lift(ws,ctrl,[],None)
    ws.clamp.assert_not_called()


@pytest.mark.parametrize('success',[True,False])
def test_flat_grip_retry(success):
    ws,ctrl = rig([])
    ctrl.current='white_once'
    ws.agent.ANY_BINS={'other':[]}
    ws.agent.SORT_LABELS={'other':'其他'}
    ws.cycle.side_effect=[EmptyGrip(),None if success else EmptyGrip()]
    obj=dict(class_id='other',xy_mm=[0,240],reachable=True)
    view=dict(stack=dict(steady=True),outline=[1],detections=[obj])
    with (patch.object(gesture_sort,'frames',side_effect=lambda *a,**k:iter([view]*3)),
          patch.object(gesture_sort,'verify_removal',return_value=None) as verify):
        if success:
            gesture_sort.run_flat(ws,ctrl)
        else:
            with pytest.raises(gesture_sort.ConfirmContinue,match='连续两次'):
                gesture_sort.run_flat(ws,ctrl)
        assert verify.call_count == int(success)
    assert ws.cycle.call_count==2 and ctrl.auto_cycles==int(success)


def test_stack_second_miss_pauses():
    ws,ctrl=rig([])
    ctrl.current='white_stack'
    ws.cycle.side_effect=EmptyGrip
    clock=[0.]
    def advance(dt):
        clock[0]+=dt
        ws.last_poll=clock[0]
        item=dict(layers=2,top='other',xy_mm=[0,238],steady=True,ready=True)
        ws.snapshot=clock[0],dict(frame_id=clock[0],outline=[1],stack=item)
    advance(0)
    ctrl._wait.side_effect=advance
    with patch.object(stack.time,'monotonic',side_effect=lambda:clock[0]):
        with pytest.raises(gesture_sort.ConfirmContinue,match='连续两次'):
            stack.run_stack(ws,ctrl)
    assert ws.cycle.call_count==2 and ctrl.auto_cycles==0


@pytest.mark.parametrize('success', [True, False])
def test_shifted_empty_grip(success):
    ws, ctrl = rig([])
    ctrl.current = 'white_once'
    ws.agent.ANY_BINS = {'recyclable': []}
    ws.agent.SORT_LABELS = {'recyclable': 'blue'}
    ws.cycle.side_effect = [EmptyGrip(), None if success else EmptyGrip()]
    feeds = []
    for xy in ([.3, 261.1], [9., 240.6]):
        obj = dict(class_id='recyclable', xy_mm=xy, confidence=.9, reachable=True,
                   bbox_px=[240, 120, 130, 150])
        feeds.append([dict(frame_id=i, stack=dict(steady=True, raw=1, layers=1),
                           pose=dict(ok=True), outline=[1], detections=[obj], _obstacles=[obj])
                      for i in range(3)])
    with patch.object(gesture_sort, 'frames', side_effect=lambda *a, **k: iter(feeds.pop(0))), \
            patch.object(gesture_sort, 'verify_removal', return_value=None):
        if success:
            gesture_sort.run_flat(ws, ctrl)
        else:
            with pytest.raises(gesture_sort.ConfirmContinue):
                gesture_sort.run_flat(ws, ctrl)
    assert [c.args[1]['xy_mm'] for c in ws.cycle.call_args_list] == [[.3, 261.1], [9., 240.6]]
    assert ctrl.auto_cycles == int(success)


@pytest.mark.parametrize('distance,cls,score,count,allowed', [
    (30,'other',.9,1,True), (22,'other',.9,2,True), (22,'other',.79,1,True),
    (22,'other',.9,1,False), (22,'kitchen',.9,1,True)])
def test_shift_refused(distance, cls, score, count, allowed):
    ws, _ = rig([])
    ws.agent.ANY_BINS = {'other': [], 'kitchen': []}
    obj = dict(class_id=cls, xy_mm=[distance,240], confidence=score, reachable=True)
    view = dict(stack=dict(layers=1), detections=[obj], _obstacles=[obj]*count)
    original = dict(class_id='other', xy_mm=[0,240])
    assert gesture_sort.retry_target(ws, view, original, allowed)[0] is None

@pytest.mark.parametrize('case', ['held', 'stop', 'disconnect', 'pose', 'changed'])
def test_149_automatic_transfer(case):
    import time
    from src.control.white_sort import grip_check as grip
    ws, ctrl = rig([149]*14 + [148 if case == 'changed' else 149])
    above = [90, 80, 60, 50, 90]
    ws.last_poll = time.monotonic() - (4 if case == 'disconnect' else 0)
    ctrl.last_sort = None
    if case == 'pose':
        ws.verify.side_effect = ValueError('pose')
    if case == 'stop':
        ws.verify.side_effect = lambda *a, **k: setattr(ws.check, 'side_effect', InterruptedError())
    args = ws, ctrl, above, None, 'other', above
    if case == 'held':
        grip.confirm_lift(*args)
    else:
        with pytest.raises(InterruptedError if case == 'stop' else ValueError):
            grip.confirm_lift(*args)
    ws.verify.assert_called_once_with(ctrl, above, tolerance=4)
    assert ctrl.last_sort is None
    assert not grip.answer_grip(ctrl, 'grip_held_old')
    ws.clamp.assert_not_called()
    ws.move.assert_not_called()
