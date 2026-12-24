from unittest.mock import Mock, patch

import pytest

from src.control.white_sort.gesture_sort import ConfirmContinue
from src.control.white_sort.stack import run_stack


@pytest.mark.parametrize('mode,message', [
    ('freeze', '8 秒'), ('reconnect', '页面已断开'), ('uncertain', '类别冲突'),
])
def test_pause_requires_new_decision(mode, message):
    ws = Mock(cfg={'observe': []}, last_poll_gap=0)
    ctrl = Mock(auto_cycles=0)
    clock = [0.]

    def advance(dt):
        clock[0] += dt
        ws.last_poll = clock[0]
        if mode == 'reconnect' and clock[0] > .5:
            ws.last_poll_gap = clock[0]
        item = dict(steady=True, ready=mode != 'uncertain', reason='类别冲突',
                    layers=2, top='other', xy_mm=[0,238])
        frame_id = 1 if mode == 'freeze' else clock[0]
        ws.snapshot = clock[0], dict(frame_id=frame_id, outline=[[1,1]], stack=item)

    advance(0)
    ctrl._wait.side_effect = advance
    with patch('src.control.white_sort.stack.time.monotonic', side_effect=lambda: clock[0]):
        with pytest.raises(ConfirmContinue, match=message):
            run_stack(ws, ctrl)
    ws.cycle.assert_not_called()
