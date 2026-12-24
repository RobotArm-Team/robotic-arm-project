"""Exercise gesture dispatch synchronously with no camera or servo worker."""
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from src.control import robot_agent as agent


class GestureFeed:
    def __init__(self):
        self.history = []

    def emit(self, gesture_id='PEACE', confidence=.95):
        self.history.append(dict(at=f'2026-12-19T12:00:{len(self.history):02d}',
                                 gesture_id=gesture_id, confidence=confidence))

    def status_dict(self):
        return dict(status='RUNNING', running=True,
                    gesture=dict(history=list(self.history)))


@pytest.fixture
def rig(monkeypatch):
    ctrl = agent.ArmController()
    ctrl.start = Mock(return_value=True)
    feed = GestureFeed()
    control = agent.GestureControl(ctrl)
    monkeypatch.setattr(agent, 'GESTURE', feed)
    monkeypatch.setattr(agent, 'CTRL', ctrl)
    monkeypatch.setattr(agent, 'GCONTROL', control)
    monkeypatch.setattr(agent, 'WHITE', Mock())
    monkeypatch.setattr(agent, 'log', Mock())
    monkeypatch.setattr(agent.threading, 'Thread', Mock())
    return SimpleNamespace(ctrl=ctrl, control=control, feed=feed)


def test_peace_requests_one_white_sort_even_after_cooldown(rig, monkeypatch):
    # Disable the cooldown so it cannot conceal processing one event twice.
    monkeypatch.setattr(agent, 'CONTROL_COOLDOWN_S', 0)
    rig.control.start()
    rig.feed.emit()
    rig.control._tick()
    rig.control._tick()
    rig.ctrl.start.assert_called_once_with('white_gesture')
    status = rig.control.status()
    assert status['count'] == 1
    assert status['last']['action'] == 'white_gesture'
    assert status['last']['gesture_id'] == 'PEACE'


def test_peace_ignores_weak_detection(rig):
    rig.control.start()
    rig.feed.emit(confidence=agent.CONTROL_MIN_CONF - .01)
    rig.control._tick()
    rig.ctrl.start.assert_not_called()
    rig.feed.emit()
    rig.control._tick()
    rig.ctrl.start.assert_called_once_with('white_gesture')


def test_enable_does_not_replay_old_peace(rig):
    rig.feed.emit()
    rig.control.start()
    rig.control._tick()
    rig.ctrl.start.assert_not_called()
    rig.feed.emit()
    rig.control._tick()
    rig.ctrl.start.assert_called_once_with('white_gesture')


def test_stale_tick_after_stop_cannot_move_arm(rig):
    rig.control.start()
    rig.control.stop()
    rig.feed.emit()
    rig.control._tick()
    rig.control.start()
    rig.control._tick()
    rig.ctrl.start.assert_not_called()


def test_busy_skips_peace_without_queuing_it(rig):
    rig.control.start()
    rig.ctrl.busy, rig.ctrl.current = True, 'wave'
    rig.feed.emit()
    rig.control._tick()
    rig.ctrl.busy, rig.ctrl.current = False, None
    rig.control._tick()
    rig.ctrl.start.assert_not_called()
    assert rig.control.status()['count'] == 0


def test_failed_reservation_does_not_report_handoff(rig):
    rig.ctrl.start.return_value = False
    rig.control.start()
    rig.feed.emit()
    rig.control._tick()
    rig.ctrl.start.assert_called_once_with('white_gesture')
    assert rig.control.status()['last'] is None
    assert agent.gesture_status()['sort_active'] is False


def test_gesture_status_reports_active_sort_not_historical_trigger(rig):
    rig.control.start()
    rig.feed.emit()
    rig.control._tick()
    rig.ctrl.busy, rig.ctrl.current = True, 'white_gesture'
    assert agent.gesture_status()['sort_active'] is True
    rig.ctrl.current = 'white_auto'
    assert agent.gesture_status()['sort_active'] is False
    rig.ctrl.busy, rig.ctrl.current = False, None
    assert agent.gesture_status()['sort_active'] is False


@pytest.mark.parametrize(('gesture', 'action'), [
    ('FIST', 'clamp_close'), ('OPEN_PALM', 'clamp_open'),
    ('POINT_UP', 'home'), ('ROCK', 'dance'), ('PINCH', 'fold'),
    ('THUMBS_UP', 'wave'),
])
def test_existing_gestures_keep_their_actions(rig, gesture, action):
    rig.control.start()
    rig.feed.emit(gesture)
    rig.control._tick()
    rig.ctrl.start.assert_called_once_with(action)
