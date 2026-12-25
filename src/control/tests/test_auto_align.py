import time
from unittest.mock import Mock, patch

import pytest

from src.control.white_sort import auto_align
from src.control.white_sort.detector import config


def sample(error, y=17):
    return [dict(ok=error <= auto_align.LIMIT, error_px=error, shift=[14,y])] * 3


@pytest.mark.parametrize('case', ['pass','failed','wrong_direction','large','closed','offline','stop','recovered'])
def test_bounded_return(case):
    now = time.monotonic()
    ws = Mock(cfg=config(),last_poll=now,last_poll_gap=0,align_started=now)
    ctrl = Mock()
    ctrl._ensure_arm.return_value.Arm_serial_servo_read.side_effect = [
        85,128,2,1,89,110 if case=='closed' else 59]
    if case=='offline':
        ws.last_poll_gap=now+1
    if case=='stop':
        ws.check.side_effect=InterruptedError
    before = dict(wrong_direction=sample(30,-17),large=sample(40),recovered=sample(26)).get(case,sample(30))
    after = sample(30 if case=='failed' else 26)
    with patch.object(auto_align,'measure',side_effect=[before,after]):
        if case in ('pass','recovered'):
            auto_align.correct_return(ws,ctrl)
        else:
            with pytest.raises((ValueError,InterruptedError)):
                auto_align.correct_return(ws,ctrl)
    if case in ('pass','failed'):
        ws.move.assert_called_once_with(ctrl,[86,127,2,1,90],1000)
    else:
        ws.move.assert_not_called()


def test_frozen_camera_cannot_trigger_motion():
    ws = Mock()
    ws.agent._vision_health.return_value = dict(status='READY',frame_count=7)
    with pytest.raises(ValueError,match='新画面'):
        auto_align.correct_return(ws,Mock())
    ws.move.assert_not_called()


@pytest.mark.parametrize('success', [True,False])
def test_continuous_reseats_for_unmatched_direction(success):
    now=time.monotonic()
    ws=Mock(cfg=config(), last_poll=now, last_poll_gap=0, align_started=now)
    ws.agent.DRY_RUN=False
    ctrl=Mock(current='white_auto',auto_cycles=1)
    ctrl._ensure_arm.return_value.Arm_serial_servo_read.side_effect=[85,128,2,1,89,59]*2
    readings = [sample(30.2,11)]
    readings += [sample(30.22),sample(26.1 if success else 30.2,11)]
    with patch.object(auto_align,'measure',side_effect=readings):
        if success:
            auto_align.correct_return(ws,ctrl)
        else:
            with pytest.raises(ValueError,match='自动回位后'):
                auto_align.correct_return(ws,ctrl)
    assert [call.args[1][1] for call in ws.move.call_args_list] == [126,128]
    with patch.object(auto_align,'measure',return_value=sample(30.2)):
        with pytest.raises(ValueError,match='一次'):
            auto_align.recover_once(ws,ctrl,sample(30.2))
    assert ws.move.call_count == 2


@pytest.mark.parametrize('case',['offline','closed','large','stop'])
def test_continuous_drift_guard(case):
    now=time.monotonic()
    ws=Mock(cfg=config(), last_poll=now, last_poll_gap=0, align_started=now)
    ws.agent.DRY_RUN=False
    ctrl=Mock(current='white_auto',auto_cycles=0)
    ctrl._ensure_arm.return_value.Arm_serial_servo_read.side_effect=[85,128,2,1,89,110]
    if case=='offline':
        ws.last_poll_gap=now+1
    if case=='stop':
        ws.check.side_effect=InterruptedError
    with patch.object(auto_align,'measure',return_value=sample(34 if case=='large' else 30)):
        with pytest.raises((ValueError,InterruptedError)):
            auto_align.recover_drift(ws,ctrl)
    assert ws.snapshot==(0,{}) and not ws.moving
    ws.move.assert_not_called()


@pytest.mark.parametrize('case',['cross','shadow_only','vertical','horizontal','off_center','filled'])
def test_cross_in_cube_shadow(case):
    import numpy as np
    import cv2
    from src.control.white_sort.geometry import shadow_cross
    patch = np.full((101,101),210,np.uint8)
    patch[:45,:65] = 95
    x = 72 if case=='off_center' else 54
    if case in ('cross','vertical','off_center'):
        cv2.line(patch,(x-2,4),(x+2,100),12,4)
    if case in ('cross','horizontal','off_center'):
        cv2.line(patch,(0,57),(100,53),12,4)
    if case=='filled':
        patch[:,:] = 5
    contrast = cv2.morphologyEx(patch,cv2.MORPH_BLACKHAT,np.ones((13,13),np.uint8))
    assert (patch<110).mean() > .25
    assert bool(shadow_cross(patch<110,contrast)) == (case=='cross')


@pytest.mark.parametrize('first_pass',[True,False])
def test_continuous_return_checks_shift_even_after_reseat(first_pass):
    from src.control.white_sort import Workspace
    ws = Workspace(Mock(DRY_RUN=False))
    ctrl = Mock(current='white_auto')
    ws.align_started = ws.last_poll = time.monotonic()
    ws.check,ws.move = Mock(),Mock()
    reasons = [] if first_pass else ['白框短边无法通过中心十字复核']
    ws.check_view = Mock(side_effect=reasons+['白框偏离观察位 30.5 像素'])
    ctrl._ensure_arm.return_value.Arm_serial_servo_read.side_effect=[86,128,2,1,90,59]
    with patch.object(auto_align,'measure',side_effect=[sample(30.5,20.6),sample(24)]):
        ws.observe_pose(ctrl,compensate=True)
    assert [c.args[1][1] for c in ws.move.call_args_list] == [126,128]*(1 if first_pass else 2)+[127]


@pytest.mark.parametrize('case',['view','auto','settled','worse','offline','changed','closed','wrong','failed'])
def test_second_degree_never_undoes_improvement(case):
    now=time.monotonic()
    ws=Mock(cfg=config(),last_poll=now,last_poll_gap=0,align_started=now)
    ws.agent.DRY_RUN=False
    ctrl=Mock(current='white_view' if case=='view' else 'white_auto')
    ctrl._ensure_arm.return_value.Arm_serial_servo_read.side_effect=[
        86,128,2,1,90,59, 86,129 if case=='changed' else 127,2,1,90,110 if case=='closed' else 60]
    readings=iter([sample(30.08,20.3),sample(30.2 if case=='worse' else 29.39),
                   sample(26 if case=='settled' else 29.42,-17 if case=='wrong' else 17),
                   sample(30 if case=='failed' else 24)])
    def read(*args):
        result=next(readings)
        if case=='offline' and result[0]['error_px']==29.42:
            ws.last_poll_gap=now+1
        return result
    with patch.object(auto_align,'measure',side_effect=read):
        if case in ('view','auto','settled'):
            auto_align.correct_return(ws,ctrl)
        else:
            with pytest.raises(ValueError):
                auto_align.correct_return(ws,ctrl)
    assert [c.args[1][1] for c in ws.move.call_args_list] == ([127,126] if case in ('view','auto','failed') else [127])


@pytest.mark.parametrize('last,expected',[(29.53,[127,126]),(26.9,[127]),(30.6,[127])])
def test_measured_settling_after_first_step(last,expected):
    now=time.monotonic()
    ws=Mock(cfg=config(), last_poll=now,last_poll_gap=0,align_started=now)
    ws.agent.DRY_RUN=False
    ctrl=Mock(current='white_view')
    ctrl._ensure_arm.return_value.Arm_serial_servo_read.side_effect=[
        86,128,2,1,90,59,86,127,2,1,90,59]
    readings=[sample(v) for v in (30.95,30.35,29.55,last,24.0)]
    with patch.object(auto_align,'measure',side_effect=readings):
        if last==30.6:
            with pytest.raises(ValueError,match='停止取件'):
                auto_align.correct_return(ws,ctrl)
        else:
            auto_align.correct_return(ws,ctrl)
    assert [c.args[1][1] for c in ws.move.call_args_list]==expected


@pytest.mark.parametrize('case',['stable','unstable','no_progress','closed','missing'])
def test_return_backlash_requires_three_readings_and_visual_progress(case):
    now=time.monotonic()
    ws=Mock(cfg=config(), last_poll=now,last_poll_gap=0,align_started=now)
    ws.agent.DRY_RUN=False
    ctrl=Mock(current='white_view')
    ctrl._ensure_arm.return_value.Arm_serial_servo_read.side_effect=[
        86,128,2,1,90,59,86,128,128,
        {'unstable':127,'missing':None}.get(case,128),2,1,90,110 if case=='closed' else 60]
    readings=[sample(v) for v in (29.75 if case=='no_progress' else 30.9,29.55,29.54,24.3)]
    with patch.object(auto_align,'measure',side_effect=readings):
        if case=='stable':
            auto_align.correct_return(ws,ctrl)
        else:
            with pytest.raises(ValueError):
                auto_align.correct_return(ws,ctrl)
    assert [c.args[1][1] for c in ws.move.call_args_list]==([127,126] if case=='stable' else [127])


@pytest.mark.parametrize('case', ['mixed', 'steady', 'drift', 'oscillate', 'moved', 'lost', 'frozen', 'stop'])
def test_borderline_camera_recheck(monkeypatch, case):
    import numpy as np
    from src.control.white_sort.geometry import rectify
    now = time.monotonic()
    ws = Mock(cfg=config(), last_poll=now, last_poll_gap=0, align_started=now)
    ctrl = Mock(current='white_auto')
    errors = [28.96, 29.04, 29.01] + [28.95]*12
    if case == 'steady':
        errors = [29.04]*3 + [28.99]*12
    if case == 'drift':
        errors = [29.04]*15
    if case == 'oscillate':
        errors = [28.98,29.04]*8
    if case == 'moved':
        errors[3] = 26.6
    counter = iter(range(16))
    def health():
        i = next(counter)
        if i == 4 and case == 'lost':
            ws.last_poll_gap = now+1
        if i == 4 and case == 'stop':
            raise InterruptedError()
        return dict(status='READY',frame_count=min(3,i) if case=='frozen' else i)
    ws.agent._vision_health.side_effect = health
    ws.agent.vision_frame.return_value = b'x'
    monkeypatch.setattr(auto_align.cv2,'imdecode',lambda *_: object())
    ref = rectify(ws.cfg['return_view_px'])
    def mat(*args,**kwargs):
        corners = ref + [14,17]
        corners[0] = ref[0] + [0,errors.pop(0)]
        return Mock(corners=np.asarray(corners))
    monkeypatch.setattr(auto_align,'find_mat',mat)
    if case in ('mixed','steady','drift'):
        batch = auto_align.measure(ws,ctrl)
        assert len(batch)==3
        assert all(p['ok']==(case!='drift') for p in batch)
        assert ws.agent.vision_frame.call_count == (9 if case=='drift' else 6)
    else:
        with pytest.raises((ValueError,InterruptedError)):
            auto_align.measure(ws,ctrl)
    ws.move.assert_not_called()
