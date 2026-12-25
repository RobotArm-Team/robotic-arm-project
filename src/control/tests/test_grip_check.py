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

@pytest.mark.parametrize('case', [
    'held', 'empty', 'stop', 'timeout', 'disconnect', 'reconnected',
    'pose', 'changed', 'late_verify', 'stop_verify', 'disconnect_verify',
])
def test_149_decision(case):
    from threading import Event
    from src.control.white_sort import grip_check as grip
    ws, ctrl = rig([149]*14 + [148 if case == 'changed' else 149])
    ctrl._stop = Event()
    previous = ctrl.last_sort = {'ok': True}
    ws.agent.SORT_LABELS = {'other': '其他垃圾'}
    ws.last_poll, ws.last_poll_gap = 100., 0.
    now = [100.]
    above = [90, 80, 60, 50, 90]
    actions = []

    def check(controller):
        if controller._stop.is_set():
            raise InterruptedError()

    def verify(*args, **kwargs):
        if case == 'pose':
            raise ValueError('姿态')
        if case == 'late_verify':
            ws.last_poll = now[0] = 160.
        if case == 'stop_verify':
            ctrl._stop.set()
        if case == 'disconnect_verify':
            now[0] += 4

    def wait(dt):
        if 'grip_id' not in ctrl.last_sort:
            return
        assert not actions
        token = ctrl.last_sort['grip_id']
        assert ctrl.last_sort['label'] == '其他垃圾'
        assert not grip.answer_grip(ctrl, 'grip_held_old')
        assert not grip.answer_grip(ctrl, 'grip_invalid_' + token)
        if case == 'stop':
            ctrl._stop.set()
        if case == 'timeout':
            ws.last_poll = now[0] = 160.
        if case in ('disconnect', 'reconnected'):
            now[0] += 4
            if case == 'reconnected':
                ws.last_poll_gap = ws.last_poll = now[0]
        action = ('grip_empty_' if case == 'empty' else 'grip_held_') + token
        actions.append(action)
        assert grip.answer_grip(ctrl, action) == (case not in ('stop','timeout'))
        assert not grip.answer_grip(ctrl, 'grip_held_' + token)
        assert not grip.answer_grip(ctrl, 'grip_empty_' + token)

    ws.check.side_effect = check
    ws.verify.side_effect = verify
    ctrl._wait.side_effect = wait
    with patch.object(grip.time, 'monotonic', side_effect=lambda:now[0]):
        args = ws, ctrl, above, None, 'other', above
        if case == 'held':
            grip.confirm_lift(*args)
        elif case == 'empty':
            with pytest.raises(EmptyGrip):
                grip.confirm_lift(*args)
            ws.observe_pose.assert_called_once()
            ws.clamp.assert_called_once_with(ctrl, False)
        elif case.startswith('stop'):
            with pytest.raises(InterruptedError):
                grip.confirm_lift(*args)
        else:
            reason = {'pose':'姿态','changed':'读数','timeout':'超时','late_verify':'超时'}
            with pytest.raises(ValueError, match=reason.get(case, '断开')):
                grip.confirm_lift(*args)
        if case in ('held','empty'):
            ws.verify.assert_called_once_with(ctrl, above, tolerance=4)
            assert ctrl._ensure_arm.return_value.Arm_serial_servo_read.call_count == 15
        if case != 'empty':
            ws.clamp.assert_not_called()
            ws.move.assert_not_called()
        assert ctrl.last_sort is previous and ctrl._grip_pending is None
        assert not grip.answer_grip(ctrl, actions[0])
