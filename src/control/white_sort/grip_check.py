"""Check the calibrated 29 mm gripper before leaving the pickup column."""
import secrets
import threading
import time


_lock = threading.Lock()


def answer_grip(ctrl, action):
    with _lock:
        pending = getattr(ctrl, '_grip_pending', None)
        if not pending or ctrl._stop.is_set() or not ctrl.busy:
            return False
        token, deadline, answers = pending
        if answers or time.monotonic() >= deadline:
            return False
        for choice in ('held', 'empty'):
            if action == 'grip_' + choice + '_' + token:
                answers.append(choice)
                return True
        return False


def ask_grip(ws, ctrl, cls, above):
    token = secrets.token_hex(10)
    started = time.monotonic()
    deadline = started + 60
    def check_pending():
        ws.check(ctrl)
        now = time.monotonic()
        if now >= deadline:
            raise ValueError('夹持确认超时，已停止，请检查夹爪')
        if now - ws.last_poll > 3 or ws.last_poll_gap > started:
            raise ValueError('分拣页面已断开，已停止，请检查夹爪')

    check_pending()
    answers = []
    previous = ctrl.last_sort
    ws.phase = '夹爪反馈 149°，等待确认，请勿伸手'
    with _lock:
        ctrl._grip_pending = token, deadline, answers
        ctrl.last_sort = dict(grip_id=token, class_id=cls, label=ws.agent.SORT_LABELS[cls])
    try:
        while True:
            check_pending()
            with _lock:
                choice = answers[0] if answers else None
            if choice:
                ws.verify(ctrl, above, tolerance=4)
                if ctrl._ensure_arm().Arm_serial_servo_read(6) != 149:
                    raise ValueError('夹爪读数已变化，已停止，请检查夹爪')
                check_pending()
                ws.agent.log('149° 现场确认 ' + choice)
                ws.phase = '已确认夹稳，准备投放' if choice == 'held' else '已确认空夹'
                return choice
            ctrl._wait(.1)
    finally:
        with _lock:
            ctrl._grip_pending = None
            ctrl.last_sort = previous


class EmptyGrip(Exception):
    """The arm has returned to observation without visiting the bin."""


def confirm_lift(ws, ctrl, high, stack_path, cls=None, above=None):
    if ws.agent.DRY_RUN:
        return
    if ws.cfg.get('cube') != 29 or ws.cfg.get('close') != 150:
        raise ValueError('夹爪标定参数已变化，停止转运')
    ws.phase = '提起后核对夹爪，尚未转向料桶'
    arm = ctrl._ensure_arm()
    values = []
    for _ in range(2):
        for _ in range(7):
            ctrl._wait(.1)
            ws.check(ctrl)
            v = arm.Arm_serial_servo_read(6)
            if v is None or not 134 <= v <= 150:
                raise ValueError('提起后夹爪反馈异常，停止转运，请检查夹爪')
            values.append(v)
        ws.agent.log('提起后夹爪采样 %s' % values)
        # 149 alone overlaps past picks. Require a stable, distinct signal.
        if all(147 <= v <= 148 for v in values[-7:]):
            return
        if min(values[-7:]) >= 149 and values[-7:].count(150) >= 2:
            break
    else:
        if not cls or not above or set(values) != {149}:
            raise ValueError('无法判断是否夹住积木，已停止转运。请检查夹爪和积木')
        if ask_grip(ws, ctrl, cls, above) == 'held':
            return
    ws.check(ctrl)
    ws.phase = '检测到空夹，返回观察位复核原目标'
    ws.agent.log(ws.phase)
    # The tool is already at the validated above-pick waypoint.
    ws.clamp(ctrl,False)
    ws.move(ctrl,high,1350)
    ws.observe_pose(ctrl,compensate=bool(stack_path or ws.cfg.get('empty_view_px')))
    ws.snapshot = (0,{})
    ws.last_scene = (None,None)
    ws.moving = False
    raise EmptyGrip()
