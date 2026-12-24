"""Bounded correction after a commanded return to the calibrated view."""
import time

import cv2
import numpy as np

from .geometry import find_mat
from .guards import alignment, LIMIT


def measure(ws, ctrl):
    samples = []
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
        corners = find_mat(im,ws.cfg).corners
        if samples and np.linalg.norm(corners-samples[0],axis=1).max() > 2:
            raise ValueError('白框位置变化，停止纠偏')
        samples.append(corners)
        if len(samples) == 3:
            return [alignment(c,ws.cfg) for c in samples]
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
    if not all(0 <= p['error_px'] <= 31 for p in readings + fresh):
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


def correct_return(ws, ctrl):
    """Only the measured downward image drift has a calibrated correction."""
    ws.phase = '自动纠偏 · 复核白框'
    before = measure(ws,ctrl)
    if all(p['ok'] for p in before):
        return
    for p in before:
        x,y = p['shift']
        if not (LIMIT < p['error_px'] <= 31 and 10 <= x <= 19 and 13 <= y <= 21):
            if ctrl.current == 'white_auto':
                return recover_once(ws,ctrl,before)
            raise ValueError('偏移不在已标定的纠偏范围，停止取件')
    if (ws.cfg.get('settled_observe') != [86,128,2,1,90] or
            ws.cfg.get('return_view_px') != [[59.73,46.66],[522.28,15.91],[636.88,440.79],[-3.93,476.86]]):
        raise ValueError('观察位标定已变化，停止纠偏')
    arm = ctrl._ensure_arm()
    for i,target in enumerate([86,128,2,1,90,60],1):
        ws.check(ctrl)
        actual = arm.Arm_serial_servo_read(i)
        if actual is None or not abs(actual-target) <= (0 if i == 2 else 1):
            raise ValueError('关节或夹爪未处于空载观察位，停止纠偏')
    if time.monotonic()-ws.last_poll > 3 or ws.last_poll_gap > ws.align_started:
        raise ValueError('页面已断开，取消纠偏')
    ws.check(ctrl)
    ws.phase = '自动纠偏 · 肩关节微调 1°'
    ws.move(ctrl,[86,127,2,1,90],1000)
    ctrl._wait(3)
    ws.phase = '自动纠偏 · 核对调整结果'
    after = measure(ws,ctrl)
    error = max(p['error_px'] for p in after)
    ws.agent.log('观察位纠偏 %.2f → %.2f px' % (before[-1]['error_px'],error))
    if not all(p['ok'] for p in after):
        if ctrl.current == 'white_auto' and error <= max(p['error_px'] for p in before)+.5:
            return recover_once(ws,ctrl,after)
        raise ValueError('微调后白框偏移 %.2f 像素，停止取件，请检查标定' % error)
