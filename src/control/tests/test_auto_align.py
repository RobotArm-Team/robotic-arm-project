import time
from unittest.mock import Mock, patch

import pytest

from src.control.white_sort import auto_align
from src.control.white_sort.detector import config


def sample(error, y=17):
    return [dict(ok=error <= 27, error_px=error, shift=[14,y])] * 3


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
    before = dict(wrong_direction=sample(28,-17),large=sample(40),recovered=sample(26)).get(case,sample(28))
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


@pytest.mark.parametrize('micro,success', [(True,True),(False,True),(True,False)])
def test_continuous_reseats_after_micro_or_unmatched_direction(micro,success):
    now=time.monotonic()
    ws=Mock(cfg=config(), last_poll=now, last_poll_gap=0, align_started=now)
    ws.agent.DRY_RUN=False
    ctrl=Mock(current='white_auto',auto_cycles=1)
    ctrl._ensure_arm.return_value.Arm_serial_servo_read.side_effect=[85,128,2,1,89,59]*2
    readings = [sample(28.44),sample(28.28)] if micro else [sample(28.2,11)]
    readings += [sample(28.22),sample(26.1 if success else 28.2)]
    with patch.object(auto_align,'measure',side_effect=readings):
        if success:
            auto_align.correct_return(ws,ctrl)
        else:
            with pytest.raises(ValueError,match='自动回位后'):
                auto_align.correct_return(ws,ctrl)
    assert [call.args[1][1] for call in ws.move.call_args_list] == ([127] if micro else [])+[126,128]
    with patch.object(auto_align,'measure',return_value=sample(28.2)):
        with pytest.raises(ValueError,match='一次'):
            auto_align.recover_once(ws,ctrl,sample(28.2))
    assert ws.move.call_count == 2+int(micro)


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
    with patch.object(auto_align,'measure',return_value=sample(34 if case=='large' else 28)):
        with pytest.raises((ValueError,InterruptedError)):
            auto_align.recover_drift(ws,ctrl)
    assert ws.snapshot==(0,{}) and not ws.moving
    ws.move.assert_not_called()
