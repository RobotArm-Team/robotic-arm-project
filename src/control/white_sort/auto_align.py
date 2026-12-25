"""Bounded correction after a commanded return to the calibrated view."""
import time

import cv2
import numpy as np

from .geometry import find_mat
from .guards import alignment, LIMIT, RETURN_LIMIT


def measure(ws, ctrl):
    # Keep the first corners as the motion reference for the entire window.
    origin = None
    readings = []
    extra = False
    last = (ws.agent._vision_health() or {}).get('frame_count')
    if not isinstance(last, int):
        raise ValueError('相机未就绪，取消纠偏')
    for _ in range(15):
        ctrl._wait(.15)
        ws.check(ctrl)
        health = ws.agent._vision_health() or {}
        seq = health.get('frame_count')
        if health.get('status') != 'READY' or not isinstance(seq,int) or seq < last:
            raise ValueError('相机状态异常，取消纠偏')
        if seq == last:
            continue
        last = seq
        jpeg = ws.agent.vision_frame()
        im = cv2.imdecode(np.frombuffer(jpeg,np.uint8),cv2.IMREAD_COLOR) if jpeg else None
        if im is None:
            raise ValueError('取帧失败，取消纠偏')
        corners = find_mat(im,ws.cfg,diagnose_drift=True).corners
        if origin is None:
            origin = corners
        if np.linalg.norm(corners-origin,axis=1).max() > 2:
            raise ValueError('白框位置变化，停止纠偏')
        pose = alignment(corners,ws.cfg)
        if pose['error_px'] > RETURN_LIMIT:
            raise ValueError('白框偏移超出自动回位范围，停止纠偏')
        readings.append(pose)
        if len(readings) < 3:
            continue
        recent = readings[-3:]
        if extra:
            _connected(ws,ctrl)
        if all(p['ok'] for p in recent):
            return recent
        # Do not average away a failed frame. Wait in place for jitter at
        # the boundary, using the same frame budget and per-pose limits.
        mixed = any(p['ok'] for p in recent)
        borderline = all(abs(p['error_px'] - p['limit_px']) <= .3 for p in recent)
        if not extra and not (mixed or borderline):
            return recent
        if not extra:
            ws.phase = '白框接近偏移上限，正在原位复核'
            ws.agent.log('观察位临界复核 ' + str([p['error_px'] for p in recent]))
            extra = True
            _connected(ws,ctrl)
        if len(readings) >= 9 and not mixed:
            return recent
    if extra:
        raise ValueError('白框偏移在上限附近波动，未连续三帧稳定，停止取件')
    raise ValueError('未收到三帧新画面，停止纠偏')


def _connected(ws, ctrl):
    ws.check(ctrl)
    if time.monotonic()-ws.last_poll > 3 or ws.last_poll_gap > ws.align_started:
        raise ValueError('页面已断开，取消自动回位')


def recover_once(ws, ctrl, readings):
    """One normal observation approach per cycle, without recursive correction."""
    if ctrl.current != 'white_auto' or ws.agent.DRY_RUN:
        raise ValueError('观察位未通过，停止取件')
    _connected(ws,ctrl)
    # Recheck after the servo has settled. Never move on missing or unstable video.
    ctrl._wait(.65)
    fresh = measure(ws,ctrl)
    if all(p['ok'] for p in fresh):
        return
    if not all(0 <= p['error_px'] <= RETURN_LIMIT for p in readings + fresh):
        raise ValueError('偏差超出自动回位范围，请检查标定')
    key = (ws.align_started, ctrl.auto_cycles)
    if getattr(ws,'_return_attempt',None) == key:
        raise ValueError('本轮已自动回位一次，白框仍偏移，停止分拣')
    if ws.cfg.get('observe') != [85,126,2,1,90] or ws.cfg.get('settled_observe') != [86,128,2,1,90]:
        raise ValueError('观察位配置已变化，取消自动回位')
    arm = ctrl._ensure_arm()
    for i,angle in enumerate(ws.cfg['settled_observe']+[60],1):
        _connected(ws,ctrl)
        value = arm.Arm_serial_servo_read(i)
        if value is None or not abs(value-angle) <= (1 if i==6 else 3):
            raise ValueError('关节或夹爪未通过检查，取消自动回位')
    ws._return_attempt = key
    ws.phase = '连续分拣 · 自动回到白区观察位（1/1）'
    ws.agent.log(ws.phase)
    for pose in ('observe','settled_observe'):
        _connected(ws,ctrl)
        ws.move(ctrl,ws.cfg[pose],900)
    ctrl._wait(1)
    _connected(ws,ctrl)
    after = measure(ws,ctrl)
    _connected(ws,ctrl)
    error = max(p['error_px'] for p in after)
    ws.agent.log('自动回位后三帧最大偏差 %.2f px' % error)
    if not all(p['ok'] for p in after):
        if _downward(after):
            return correct_return(ws,ctrl,before=after)
        raise ValueError('自动回位后偏差仍为 %.2f 像素，停止分拣，请检查标定' % error)
    ws.phase = '自动回位完成，重新识别'


def recover_drift(ws,ctrl):
    """Recover between picks, including during removal verification."""
    ws.moving = True
    ws.snapshot = 0, {}
    ws.last_scene = (None,None)
    try:
        _connected(ws,ctrl)
        recover_once(ws,ctrl,measure(ws,ctrl))
    finally:
        ws.moving = False


def _downward(readings):
    return len(readings) == 3 and all(
        LIMIT < p['error_px'] <= RETURN_LIMIT and 10 <= p['shift'][0] <= 19 and 13 <= p['shift'][1] <= 21
        for p in readings)


def _verify_empty(ws, ctrl, shoulder, improvement=0):
    arm = ctrl._ensure_arm()
    for i,target in enumerate([86,shoulder,2,1,90,60],1):
        _connected(ws,ctrl)
        actual = arm.Arm_serial_servo_read(i)
        # Backlash at the intermediate 127° command can leave feedback at
        # 128°. Require visible convergence and three matching reads before
        # the last step to the normal 126° observation shoulder setting.
        if i == 2 and shoulder == 127 and actual == 128 and improvement >= 1:
            for _ in range(2):
                ctrl._wait(.12)
                _connected(ws,ctrl)
                if arm.Arm_serial_servo_read(2) != actual:
                    raise ValueError('肩关节反馈不稳定，停止纠偏')
            ws.agent.log('肩关节反馈连续三次 128°，白框偏差已降低 %.2f px' % improvement)
            continue
        if actual is None or not abs(actual-target) <= (0 if i == 2 else 1):
            raise ValueError('关节或夹爪未处于空载观察位，停止纠偏（%d 号反馈 %s，目标 %d）' %
                             (i,actual,target))


def correct_return(ws, ctrl, before=None):
    """Only the measured downward image drift has a calibrated correction."""
    ws.phase = '自动纠偏 · 复核白框'
    if before is None:
        before = measure(ws,ctrl)
    if all(p['ok'] for p in before):
        return
    if not _downward(before):
        if ctrl.current == 'white_auto':
            return recover_once(ws,ctrl,before)
        raise ValueError('偏移不在已标定的纠偏范围，停止取件')
    if (ws.cfg.get('settled_observe') != [86,128,2,1,90] or
            ws.cfg.get('return_view_px') != [[59.73,46.66],[522.28,15.91],[636.88,440.79],[-3.93,476.86]]):
        raise ValueError('观察位标定已变化，停止纠偏')
    _verify_empty(ws,ctrl,128)
    _connected(ws,ctrl)
    ws.phase = '自动纠偏 · 肩关节微调 1°'
    ws.move(ctrl,[86,127,2,1,90],1000)
    ctrl._wait(3)
    ws.phase = '自动纠偏 · 核对调整结果'
    after = measure(ws,ctrl)
    _connected(ws,ctrl)
    error = max(p['error_px'] for p in after)
    ws.agent.log('观察位纠偏 %.2f → %.2f px' % (before[-1]['error_px'],error))
    if all(p['ok'] for p in after):
        return
    # Reseating at 128° undoes the first correction. Check again at 127°,
    # then allow just one more degree within the normal observation range.
    if (ctrl.current in ('white_auto','white_view') and not ws.agent.DRY_RUN
            and ws.cfg.get('observe') == [85,126,2,1,90]
            and error < min(p['error_px'] for p in before) and _downward(after)):
        for _ in range(3):
            ctrl._wait(.65)
            _connected(ws,ctrl)
            settled = measure(ws,ctrl)
            _connected(ws,ctrl)
            previous = error
            error = max(p['error_px'] for p in settled)
            ws.agent.log('肩关节 127° 等待稳定 %.2f → %.2f px' % (previous,error))
            if all(p['ok'] for p in settled):
                return
            if error < previous-.5:
                continue
            if (not _downward(settled) or error >= min(p['error_px'] for p in before)
                    or error > previous+.5):
                break
            _verify_empty(ws,ctrl,127,min(p['error_px'] for p in before)-error)
            _connected(ws,ctrl)
            ws.phase = '复核仍偏移，肩关节再微调 1°（2/2）'
            ws.move(ctrl,[86,126,2,1,90],1000)
            ctrl._wait(3)
            _connected(ws,ctrl)
            final = measure(ws,ctrl)
            _connected(ws,ctrl)
            error = max(p['error_px'] for p in final)
            ws.agent.log('观察位二次纠偏后三帧最大偏差 %.2f px' % error)
            if all(p['ok'] for p in final):
                return
            break
    raise ValueError('微调后白框偏移 %.2f 像素，停止取件，请检查标定' % error)
