"""Exclusive PEACE handoff and continuous white-mat acquisition."""
import math
import time

from . import cv2, np, same_target, representative_target
from .stack import SceneChanged, run_stack


def check_page(ws):
    # A later reconnection does not re-arm a session interrupted during a lift.
    if time.monotonic() - ws.last_poll > 3 or ws.last_poll_gap > ws.gesture_connected:
        raise ValueError('分拣页面已断开，停止取件')


def handoff(ws, ctrl):
    started = time.monotonic()
    ws.moving = True
    ws.snapshot = 0, {}
    ws.phase = '正在释放手势摄像头'
    ws.agent.release_gesture_camera()
    ws.check(ctrl)
    ws.phase = '正在启动分拣摄像头'
    ws.agent.vision_start()
    deadline = time.monotonic() + 10
    first = None
    while time.monotonic() < deadline:
        ws.check(ctrl)
        health = ws.agent._vision_health() or {}
        seq = health.get('frame_count')
        if health.get('status') == 'READY' and isinstance(seq, int) and seq > 0:
            if first is not None and seq > first:
                jpeg = ws.agent.vision_frame()
                image = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR) if jpeg else None
                if image is None or image.shape != (480, 640, 3):
                    raise ValueError('分拣摄像头未输出标定所需的 640×480 画面')
                break
            first = seq
        else:
            first = None
        ctrl._wait(.1)
    else:
        raise ValueError('分拣摄像头未连续出帧，已取消动作')

    # Only a live status request can start the detector and keep this run alive.
    ws.phase = '等待分拣页面连接，请远离机械臂'
    ready = time.monotonic()
    while ws.last_poll <= started:
        ws.check(ctrl)
        if time.monotonic() - ready > 8:
            raise ValueError('没有收到分拣页面状态请求，已取消动作')
        ctrl._wait(.1)
    ws.gesture_connected = time.monotonic()
    ws.phase = '即将回到白区观察位，请远离机械臂'
    # Camera release and startup happen during the withdrawal interval.
    ctrl._wait(max(0, started + 2.5 - time.monotonic()))
    check_page(ws)
    ws.check(ctrl)
    ws.observe_pose(ctrl, compensate=bool(ws.cfg.get('empty_view_px')))
    ctrl._wait(.45)
    ws.moving = False


def isolated_stack(view):
    # The stack solver is calibrated for a single column near the central seam.
    stack = view.get('stack', {})
    if not stack.get('ready') or stack.get('layers') not in (1, 2, 3, 4):
        return False
    cx = stack.get('seam_px', [285])[0]
    boxes = view.get('_obstacles', [])
    return bool(boxes) and all(abs(x + w / 2 - cx) <= 65 and y + h <= 420
                               for x, y, w, h in (obj['bbox_px'] for obj in boxes))


def frames(ws, ctrl, warmup=False):
    """Only distinct post-motion frames. Never time out on a healthy empty mat."""
    start = time.monotonic()
    last = None
    while True:
        ws.check(ctrl)
        if getattr(ctrl,'current',None) in ('white_auto', 'white_once', 'sort_any'):
            if time.monotonic() - ws.last_poll > 3:
                raise ValueError('分拣页面已断开，停止取件')
        else:
            check_page(ws)
        now = time.monotonic()
        stamp, view = ws.snapshot
        if warmup and last is None:
            ws.phase = '观察位已到达，等待白区模型首次识别'
        if now - max(start, stamp) > (30 if warmup and last is None else 4):
            raise ValueError('分拣相机或识别未更新，停止取件')
        if stamp > start and 0 <= now-stamp < 1.6 and view.get('frame_id') != last:
            last = view.get('frame_id')
            if (getattr(ctrl,'current',None) == 'white_auto' and stable(view)
                    and (view.get('pose') or {}).get('ok') is False):
                from .auto_align import recover_drift
                recover_drift(ws,ctrl)
                start = time.monotonic()
                # Break consecutive target and removal evidence across a return.
                yield {'error':'观察位已复核，等待新画面'}
                continue
            yield view
        elif stamp > start and view.get('error') and not view.get('frame_id'):
            raise ValueError(view['error'])
        ctrl._wait(.03)


def stable(view):
    return view.get('outline') and not view.get('error') and view.get('stack', {}).get('steady')


class ConfirmContinue(ValueError):
    """Current action has ended. Only a new operator request may resume it."""


class StillPresent(Exception):
    pass


def candidate(ws, view, anchor=None, nearest=False):
    from .guards import priority
    rejected = None
    for obj in sorted(view.get('detections', []),
                      key=lambda o: priority(o, view.get('_obstacles', []), anchor)):
        if obj.get('class_id') not in ws.agent.ANY_BINS or not obj.get('xy_mm'):
            continue
        # In continuous mode a blocked near cube is a reason to recheck,
        # never permission to descend towards a farther cube.
        if nearest:
            if obj.get('reason') == '中心在白框外':
                continue
            if obj.get('reachable') and ws.flat_path(obj):
                return obj
            return dict(obj, reachable=False, reason=obj.get('reason') or '补偿后无可达轨迹')
        if not obj.get('reachable') and obj.get('reason') not in ('相邻积木过近','超出关节可达范围','补偿后无可达轨迹，请向白框中心移动积木'):
            continue
        path = ws.flat_path(obj)
        if obj.get('reachable') and path:
            return obj
        if rejected is None:
            rejected = dict(obj, reachable=False, reason=obj.get('reason') or '补偿后无可达轨迹')
    return rejected


def verify_removal(ws, ctrl, target):
    ws.phase = '正在复核原抓取位置'
    start = time.monotonic()
    present = clear = 0
    anchor, count = None, 0
    for view in frames(ws, ctrl):
        if time.monotonic() - start > 10:
            raise ValueError('无法确认积木已移走，请检查夹持和白区定位')
        obstacles = view.get('_obstacles')
        # A missed detection, camera fault or moving scene is not a failed pick.
        same = [o for o in view.get('detections', []) if o.get('xy_mm')
                and o['class_id'] == target.get('class_id')
                and math.dist(o['xy_mm'], target['xy_mm']) < 18]
        present = present+1 if stable(view) and len(same)==1 else 0
        if present >= 3:
            raise StillPresent()
        if (stable(view) and obstacles is not None
                and all(obj.get('xy_mm') and math.dist(obj['xy_mm'], target['xy_mm']) >= 18
                        for obj in obstacles)):
            clear += 1
            # At most two confirmations can overlap removal verification.
            # Require a new matching frame after returning to acquisition.
            if view.get('reachable') and ws.flat_path(view):
                count = min(2, count+1) if same_target(anchor, view) else 1
                anchor = view
            else:
                anchor, count = None, 0
            if clear == 3:
                return (time.monotonic(), anchor, count) if count else None
        else:
            clear = 0
            anchor, count = None, 0


def run_gesture(ws, ctrl):
    handoff(ws, ctrl)
    return run_flat(ws, ctrl, gesture=True, auto=True)


def single_block(view):
    return (len(view.get('detections', [])) == 1
            and len(view.get('_obstacles', [])) == 1
            and view.get('stack', {}).get('layers') == 1)


def retry_target(ws, view, original, allow_shift):
    matches = [o for o in view.get('detections', []) if o.get('xy_mm')
               and o.get('class_id') == original['class_id']]
    if not matches:
        return None, '未找到原类别积木'
    distances = [math.dist(o['xy_mm'], original['xy_mm']) for o in matches]
    nearby = [o for o, d in zip(matches, distances) if d < 18]
    # Only a confirmed empty lift of an isolated cube permits a one-width shift.
    if (not nearby and allow_shift and single_block(view)
            and distances[0] <= 29 and matches[0].get('confidence', 0) >= .80
            and matches[0].get('reachable')):
        nearby = matches
    if len(nearby) != 1:
        return None, ('附近有多个同类目标' if nearby else
                      '最近同类积木偏移 %.1f mm，未满足重抓条件' % min(distances))
    obj = nearby[0]
    return candidate(ws, dict(view, detections=nearby), nearest=True), obj.get('reason') or '等待轨迹通过'


def run_flat(ws, ctrl, gesture=False, auto=False):
    from .grip_check import EmptyGrip
    first = gesture
    seed = None
    retry = None
    allow_shift = False
    while True:
        start = time.monotonic()
        samples = []
        ws.phase = '正在重新定位，请勿伸手' if retry else '等待白区出现可抓取的积木'
        for view in frames(ws, ctrl, warmup=first):
            if retry:
                ws.agent.log('重试复核 原点=%s 单块扩展=%s 上一步=%s 新帧=%s 目标=%s' % (
                    retry['xy_mm'], allow_shift, ws.phase, view.get('frame_id'),
                    [(o.get('class_id'), o.get('xy_mm'), o.get('confidence'), o.get('reason'))
                     for o in view.get('detections', [])]))
            if time.monotonic()-start > (10 if retry else 25 if auto else 6) and (retry or not gesture):
                if retry:
                    raise ConfirmContinue('未执行重抓，重新定位超时。' + ws.phase)
                reason = view.get('error') or view.get('reason') or ws.phase
                raise ConfirmContinue('未找到稳定的白区目标。' + str(reason))
            if seed and 0 <= time.monotonic()-seed[0] < 1.2:
                samples = [seed[1]] * seed[2]
            seed = None
            first = False
            stack = view.get('stack', {})
            if not stable(view):
                samples.clear()
                ws.phase = view.get('error') or '等待白区画面稳定'
                continue
            if gesture and not retry and stack.get('layers') in (2, 3, 4) and isolated_stack(view):
                run_stack(ws, ctrl, gesture=True)
                break
            if stack.get('blocked') or stack.get('raw') in (2, 3, 4) or stack.get('layers') in (2, 3, 4):
                samples.clear()
                ws.phase = stack.get('reason') or '等待单堆位置与层数确认'
                continue
            if retry and (auto or retry.get('reachable')):
                target, reason = retry_target(ws, view, retry, allow_shift)
                if not target:
                    samples.clear()
                    ws.phase = '重抓定位中，请勿伸手。' + reason
                    continue
            else:
                target = candidate(ws, view, samples[-1] if samples else None, nearest=auto)
            if not target:
                samples.clear()
                ws.phase = view.get('reason') or ('等待目标位置可达' if view.get('_obstacles')
                                                   else '白区暂无积木，持续识别中')
                continue
            if samples and (samples[0]['reachable'] != target['reachable']
                            or bool(samples[0].get('near_offset_mm')) != bool(target.get('near_offset_mm'))
                            or samples[0]['class_id'] != target['class_id']
                            or math.dist(samples[0]['xy_mm'], target['xy_mm']) >= 5):
                samples.clear()
            samples.append(target)
            ws.phase = ('自动重试 1/1 · ' if retry else '') + '按坐标规划（%d/3）' % len(samples)
            if len(samples) < 3:
                continue
            item = representative_target(samples)
            ws.check(ctrl)
            if not item['reachable']:
                ws.agent.log('坐标规划未通过 xy=%s 原因=%s 重试=%s' %
                             (item['xy_mm'],item['reason'],bool(retry)))
                if auto and retry:
                    label = ws.agent.SORT_LABELS.get(item['class_id'],item['class_id'])
                    raise ConfirmContinue('最近目标%s（距底座 %.1f mm）暂不可抓：%s。未跳过该目标，停止后请检查间距。'
                                          % (label,math.hypot(*item['xy_mm']),item['reason']))
                if retry:
                    x,y = item['xy_mm']
                    raise ConfirmContinue('本次规划未下探（X %.1f，Y %.1f mm）。%s。继续将重新取帧规划。'
                                          % (x,y,item['reason']))
                retry = item
                ws.phase = '正在重新定位并检查夹爪空间'
                break
            try:
                if retry and retry.get('reachable'):
                    ws.agent.log('重抓进入动作复核 原点=%s 新坐标=%s' % (retry['xy_mm'], item['xy_mm']))
                ws.cycle(ctrl, item)
                seed = verify_removal(ws, ctrl, item)
            except EmptyGrip:
                if retry and retry.get('reachable'):
                    raise ConfirmContinue('连续两次未夹住积木，已停止。是否继续抓取？')
                retry = item
                allow_shift = (ws.cfg.get('cube') == 29 and single_block(view)
                               and item.get('confidence', 0) >= .80)
                samples.clear()
                ws.phase = '空夹，重新定位原积木 · 重抓 1/1'
                break
            except StillPresent:
                if retry:
                    raise ConfirmContinue('自动重试后原位置仍有同类积木')
                retry = item
                ws.phase = '原目标仍在，正在重新取帧'
                break
            except SceneChanged:
                samples.clear()
                ws.phase = '画面变化，重新识别'
                continue
            retry = None
            allow_shift = False
            ws.agent.log('分拣复核 已移走')
            ctrl.auto_cycles += 1
            ctrl.last_sort = dict(ok=True, removed=True, class_id=item['class_id'],
                                  xy_mm=item['xy_mm'], label=ws.agent.SORT_LABELS[item['class_id']])
            if not auto or (not gesture and ctrl.auto_cycles >= 10):
                return
            break
