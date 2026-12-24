"""White mat sorting on the board. Only an explicit action can request motion."""
import math
import os
import threading
import time

from .detector import Detector, MODEL, config, cv2, np
from .kinematics import corner_weight, plan

ACTIONS = {'white_view', 'white_once', 'white_auto', 'sort_any'}
# 5 号舵机角度增大时夹爪在世界坐标中的旋转方向。斜放积木实测：+1 会把两爪
# 转到积木的对角棱上（偏差 2*(yaw-reach)≈48°），-1 才让两爪正对左右两个侧面。
# 现场核对可临时用环境变量覆盖：WHITE_JAW_SIGN=0 不转腕、1 或 -1 切换方向。
JAW_SIGN = int(os.environ.get('WHITE_JAW_SIGN', '-1') or 0)


def same_target(a, b):
    # 斜放积木的类别会在帧间跳动，位置一致即视为同一目标，类别由多帧投票决定。
    return (a and b and a.get('reachable') and b.get('reachable')
            and math.dist(a['xy_mm'], b['xy_mm']) < 8)


def representative_target(samples):
    """Select the observed point with minimum total distance to the others."""
    return min(samples, key=lambda a: sum(math.dist(a['xy_mm'], b['xy_mm']) for b in samples))


def consensus_yaw(samples, spread=12):
    """多帧棱方向的共识值，避免单帧抖动把夹爪转到对角棱上。

    棱方向以 90° 为周期，跨 0/90 的跳变先按 ±45° 归一到参考帧同一侧再取中位数。
    各帧分歧超过 spread 度说明证据不足，返回 None 由调用方按默认腕角处理。
    """
    vals = [float(v) for v in samples if isinstance(v, (int, float))]
    if not vals:
        return None
    ref = vals[0]
    mapped = sorted(ref + (v-ref+45) % 90 - 45 for v in vals)
    if mapped[-1]-mapped[0] > spread:
        return None
    return mapped[len(mapped)//2] % 90


def confirmed_view(data, history):
    """Use calibrated positions even when the camera cuts off a block."""
    candidates = []
    confirmed = []
    for item in data['detections']:
        x, y, w, h = item['bbox_px']
        clipped = min(x, y, 640-x-w, 480-y-h) <= 2
        if 'xy_mm' not in item or item['confidence'] < (.50 if clipped else .65):
            continue
        if clipped and (w < 50 or h < 45 or w > 228 or h > 270):
            continue
        candidates.append(item)
        matches = [old for frame in history for old in frame
                   if math.dist(old['xy_mm'], item['xy_mm']) < 8]
        if not matches:
            continue
        display = dict(item)
        if item['confidence'] < .65 or not any(m['confidence'] >= .65 for m in matches):
            display['reachable'] = False
            if item.get('reason') in (None, '置信度不足'):
                display['reason'] = '边缘类别待确认，仅预览'
        confirmed.append(display)
    confirmed.sort(key=lambda item: not item['reachable'])
    # 斜放积木的检测会间歇性漏帧，保留最近几帧候选而不是只比上一帧。
    history[:] = (history + [candidates])[-4:]
    view = {key: data[key] for key in ('stack', 'frame_id', 'model', 'outline', 'unreachable',
                                        'inference_ms', 'error') if key in data}
    # Removal verification still needs every raw obstacle, including clipped boxes.
    view['_obstacles'] = data['detections']
    view['detections'] = confirmed
    if confirmed:
        view.update(confirmed[0])
    elif data['detections'] and not data.get('error'):
        view['reason'] = '检测到候选框，等待稳定识别'
    return view


class Workspace:
    def __init__(self, agent):
        self.agent = agent
        self.cfg = config()
        self.last_poll = 0
        self.snapshot = (0, {})
        self.phase = ''
        self.moving = False
        self.lock = threading.Lock()
        self.worker = None
        # 最近一次实际执行过的抓取点与姿态，用于保持 IK 分支连续。
        self.last_pick = None

    def status(self, online):
        now = time.monotonic()
        if online:
            self.last_poll = now
            with self.lock:
                if self.worker is None or not self.worker.is_alive():
                    self.worker = threading.Thread(target=self.watch, daemon=True)
                    self.worker.start()
        stamp, data = self.snapshot
        fresh = online and not self.moving and 0 <= now-stamp < 1.6
        data = {k: v for k, v in data.items() if k != "_obstacles"}
        return dict(data if fresh else {}, model=MODEL, fresh=fresh, phase=self.phase,
                    stack_auto=True,
                    enabled=self.cfg['motion_enabled'], moving=self.moving,
                    age_ms=int(1000*(now-stamp)) if fresh else None)

    def watch(self):
        from .stack import Stack, SceneCheck
        scene = SceneCheck()
        stack = Stack()
        from .review import Review
        review = Review()
        detector = None
        previous = None
        history = []
        last = 0
        while True:
            if self.moving or time.monotonic()-self.last_poll > 4:
                stack = Stack()
                scene = SceneCheck()
                review = Review()
                previous = None
                history.clear()
                time.sleep(.2)
                continue
            try:
                if detector is None:
                    detector = Detector(self.cfg)
                health = self.agent._vision_health() or {}
                seq = health.get('frame_count')
                if health.get('status') != 'READY' or not isinstance(seq,int):
                    raise ValueError('等待相机新帧')
                if seq == previous:
                    time.sleep(.08)
                    continue
                previous = seq
                stamp = time.monotonic()
                frame = self.agent.vision_frame()
                if not frame:
                    raise ValueError('未取到相机画面')
                im = cv2.imdecode(np.frombuffer(frame,np.uint8), cv2.IMREAD_COLOR)
                if not scene.update(im,stamp):
                    stack = Stack()
                    review = Review()
                    history.clear()
                    self.snapshot = stamp, dict(frame_id=str(seq), detections=[], stack=dict(
                        steady=False, ready=False, blocked=True, reason='等待观察画面稳定'))
                    time.sleep(.08)
                    continue
                data = detector.detect(im,seq)
                try:
                    data['stack'] = stack.observe(im,data,self.cfg,stamp,detector)
                    data['stack']['steady'] = True
                    self.last_scene = stamp,scene.previous
                except Exception as exc:
                    stack = Stack()
                    data['stack'] = {'ready':False,'blocked':True,'reason':str(exc)}
                if data['stack'].get('blocked') or data['stack'].get('raw') in (2,3,4) or data['stack'].get('layers') in (2,3,4):
                    for obj in [data]+data['detections']:
                        obj.update(reachable=False,reason='检测到堆叠，请使用逐层分拣')
                if not self.moving:
                    if stamp - last > 1.6 or data.get('error'):
                        history.clear()
                    last = stamp
                    view = confirmed_view(data, history)
                    try:
                        review.update(view, im, frame, detector, stamp)
                    except Exception as exc:
                        review = Review()
                        view['review_error'] = str(exc)
                    if not self.moving:
                        self.snapshot = stamp, view
                time.sleep(.08)
            except Exception as e:
                stack = Stack()
                scene = SceneCheck()
                review = Review()
                history.clear()
                self.snapshot = time.monotonic(), {'error':str(e), 'detections':[]}
                time.sleep(.6)

    def check(self, ctrl):
        if ctrl._stop.is_set():
            raise self.agent.StopRequested()
        if self.agent.GCONTROL.enabled or getattr(getattr(self.agent,'VCONTROL',None),'enabled',False):
            raise ValueError('请先关闭手势和语音控制')
        if not self.cfg['motion_enabled']:
            raise ValueError('白区标定为仅预览')

    def verify(self, ctrl, q, tolerance=4, settle=0):
        if self.agent.DRY_RUN:
            return
        arm = ctrl._ensure_arm()
        for i, target in enumerate(q,1):
            self.check(ctrl)
            val = None
            for _ in range(4):
                val = arm.Arm_serial_servo_read(i)
                if val is not None and abs(target-val) <= tolerance:
                    break
                ctrl._wait(.09)
            if val is None or abs(target-val) > tolerance:
                # 观察位贴近低角度限位，舵机常停在几度的机械余量处，不应中止整段动作。
                if settle and val is not None and abs(target-val) <= settle:
                    self.agent.log('%d 号舵机反馈 %s°，目标 %d°，限位余量内继续' % (i,val,target))
                    continue
                # 低角度带负载时舵机响应慢，先慢速补发一次再判定。
                arm.Arm_serial_servo_write(i,target,900)
                ctrl._wait(1.0)
                again = arm.Arm_serial_servo_read(i)
                if again is not None and abs(target-again) <= tolerance:
                    self.agent.log('%d 号舵机补发后到位 %s°' % (i,again))
                    continue
                raise ValueError('%d 号舵机反馈 %s°，补发后 %s°，目标 %d°，已中止'
                                 % (i,val,again,target))

    def move(self, ctrl, q, ms=1100, settle=0):
        self.check(ctrl)
        if len(q)!=5 or not all(0<=x<=180 for x in q):
            raise ValueError('姿态超出关节限位')
        ctrl._move(q,ms)
        ctrl._wait(.12)
        self.verify(ctrl,q,4,settle)

    def clamp(self, ctrl, closed, gentle=False):
        self.check(ctrl)
        target = self.cfg['close'] if closed else 60
        if not self.agent.DRY_RUN:
            arm = ctrl._ensure_arm()
            if closed and gentle:
                # Let the cube settle between the jaws before final closure.
                arm.Arm_serial_servo_write(6, 125, 650)
                ctrl._wait(.75)
                self.check(ctrl)
            arm.Arm_serial_servo_write(6,target,500)
            ctrl._wait(.85 if closed else .6)
            feedback = arm.Arm_serial_servo_read(6)
            self.agent.log('白区夹爪 目标=%s° 实际=%s°' % (target, feedback))
            if feedback is None or abs(feedback-target) > (16 if closed else 5):
                raise ValueError('夹爪角度反馈异常，已停止后续动作')
            return feedback
        return None

    def acquire(self, ctrl, auto):
        self.phase = '正在核对目标位置'
        self.verify(ctrl,self.cfg['observe'],3,8)
        start = time.monotonic()
        last_id, anchor, samples = None, None, []
        while time.monotonic()-start < (25 if auto else 10):
            self.check(ctrl)
            now = time.monotonic()
            if now-self.last_poll > 3:
                raise ValueError('分拣页面已断开，停止取件')
            stamp, data = self.snapshot
            if stamp > start and data.get('error'):
                raise ValueError(data['error'])
            if stamp > start and data.get('frame_id') != last_id and now-stamp < 1.2:
                last_id = data.get('frame_id')
                if data.get('reachable') is False:
                    samples, anchor = [], None
                    self.phase = data.get('reason','等待可抓取的积木')
                elif data.get('reachable'):
                    if not same_target(anchor,data):
                        samples, anchor = [data], data
                    else:
                        samples.append(data)
                    if len(samples) >= 3:
                        # 同一位置连续复核通过；类别取多帧多数票、位置取中位数，
                        # 朝向也取多帧共识，避免最后一帧的 yaw 抖动决定腕角。
                        votes = {}
                        for sample in samples:
                            votes[sample['class_id']] = votes.get(sample['class_id'],0)+1
                        xs = sorted(s['xy_mm'][0] for s in samples)
                        ys = sorted(s['xy_mm'][1] for s in samples)
                        return dict(data, class_id=max(votes,key=votes.get),
                                    xy_mm=[xs[len(xs)//2], ys[len(ys)//2]],
                                    yaw_deg=consensus_yaw([s.get('yaw_deg') for s in samples]))
                    self.phase = '正在核对目标位置 %d/3' % len(samples)
                else:
                    # 这一帧只是没通过复核，不能据此判定目标变了。
                    self.phase = data.get('reason') or self.phase
            if now-max(stamp,start) > 2.5:
                raise ValueError('相机或推理超时，已停止')
            ctrl._wait(.08)
        raise ValueError('等待超时，未找到连续三帧稳定且可达的目标')

    def jaw_angle(self, item):
        """让夹爪两个面正对积木的竖直面；返回 5 号舵机角度。"""
        yaw = item.get('yaw_deg')
        if not JAW_SIGN or not isinstance(yaw, (int, float)):
            return 90
        x, y = item['xy_mm']
        # xy_mm 已经是以底座为原点的坐标，不要再减白板中心。
        reach = math.degrees(math.atan2(x, y))
        turn = (JAW_SIGN*(yaw-reach) + 45) % 90 - 45
        return int(round(90 + turn))

    def cycle(self, ctrl, item, stack_path=None, drop=0, force_jaw=None, radial=0.0):
        from .stack import matches
        cls = item['class_id']
        jaw = 90 if stack_path else (self.jaw_angle(item) if force_jaw is None else force_jaw)
        # 径向试探：沿底座→目标方向平移抓取点，用于现场自校正转腕偏移。
        tx, ty = item['xy_mm']
        if radial:
            a = math.atan2(tx, ty)
            tx, ty = tx + radial*math.sin(a), ty + radial*math.cos(a)
        if not stack_path and force_jaw is None and not isinstance(item.get('yaw_deg'), (int, float)):
            self.agent.log('未取得稳定的积木朝向，本次按 90° 抓取')
        prefer = None
        if self.last_pick and math.dist(self.last_pick[0], item['xy_mm']) < 40:
            prefer = self.last_pick[1]
        path = stack_path or plan(tx, ty, self.cfg, jaw=jaw, drop=drop, prefer=prefer)
        if not path and jaw != 90:
            # 斜放积木转过腕角后个别位置无解，退回正向姿态再试，避免整次分拣报错。
            self.agent.log('腕角 %d° 无可行轨迹，退回 90° 抓取' % jaw)
            jaw = 90
            path = plan(tx, ty, self.cfg, jaw=jaw, drop=drop, prefer=prefer)
        if not path or cls not in self.agent.ANY_BINS:
            raise ValueError('抓取或料筐位置无效')
        self.verify(ctrl,self.cfg['observe'],3,8)
        stamp, current = self.snapshot
        if stack_path:
            from .stack import SceneCheck, SceneChanged
            current_item = current.get('stack',{})
            scene_stamp,reference = getattr(self,'last_scene',(None,None))
            if (scene_stamp!=stamp or not current_item.get('steady') or not matches(item,current_item)
                    or time.monotonic()-stamp>1.6 or not current.get('outline') or current.get('error')):
                raise SceneChanged()
            jpeg = self.agent.vision_frame()
            image = cv2.imdecode(np.frombuffer(jpeg,np.uint8),cv2.IMREAD_COLOR) if jpeg else None
            if (image is None or image.shape!=(480,640,3) or time.monotonic()-stamp>1.6
                    or SceneCheck.changed(reference,SceneCheck.thumbnail(image))):
                raise SceneChanged()
            self.check(ctrl)
        elif time.monotonic()-stamp>1.2 or not same_target(item,current):
            raise ValueError('目标已变化，取消抓取')
        self.moving = True
        self.snapshot = 0, {}
        self.phase = '正在抓取' + self.agent.SORT_LABELS[cls]
        self.clamp(ctrl,False)
        # Travel above the mat first. Rotate only while raised.
        high = [path['pick'][0],80,60,50,jaw]
        self.move(ctrl,high,1450)
        self.move(ctrl,path['above'],1450)
        reach = math.degrees(math.atan2(item['xy_mm'][0], item['xy_mm'][1]))
        self.agent.log('白区抓取 xy=%s 径向=%+.1f 朝向=%s 方位=%.1f 腕角=%d 目标=%s'
                       % (item['xy_mm'], radial, item.get('yaw_deg'), reach, jaw, path['pick']))
        diagonal = bool(stack_path) or corner_weight(*item['xy_mm'], self.cfg) > .4
        # Only the calibrated far-right trajectory has a validated lift waypoint.
        far_right = (path['pick'] == [76, 4, 61, 92, 90] and
                     path['above'] == [76, 20, 46, 95, 90])
        self.move(ctrl,path['above'],1450)
        self.move(ctrl,path['pick'],1500 if diagonal or far_right else 1200)
        # 到位后留出稳定时间，避免大臂尚未到角度就闭合夹爪。
        ctrl._wait(.3)
        self.check(ctrl)
        feedback = self.clamp(ctrl,True, gentle=diagonal or far_right)
        self.last_pick = (list(item['xy_mm']), path['pick'][:])
        # 舵机回读无法区分"夹住积木"（149°）与"空夹"（148~149°），
        # 因此不再据此中止。是否真的抓到交给上层按"层数是否减少"判断。
        if far_right:
            ctrl._wait(.4)
            # First 8.5 mm of the lift, with <1 mm lateral travel in FK.
            self.move(ctrl,[76, 8, 57, 93, 90],900)
            if not self.agent.DRY_RUN:
                angle = ctrl._ensure_arm().Arm_serial_servo_read(6)
                self.agent.log('右上角初提夹爪=%s°' % angle)
                if angle is None or abs(angle-self.cfg['close']) > 16:
                    raise ValueError('初提夹爪反馈异常，停止继续抬升')
        if stack_path and item.get('layers') == 2:
            # Let the grip settle and lift slowly along the checked trajectory.
            ctrl._wait(.45)
            self.move(ctrl,path['above'],2200)
        else:
            self.move(ctrl,path['above'],1650 if far_right else 1200)
        if not self.agent.DRY_RUN:
            feedback = ctrl._ensure_arm().Arm_serial_servo_read(6)
            self.agent.log('白区提起后夹爪=%s°' % feedback)
            if feedback is None or abs(feedback-self.cfg['close']) > 16:
                raise ValueError('提起后夹爪反馈异常，停止转向料筐')
        self.move(ctrl,high,1350)
        self.phase = '正在向料筐投放'
        dest = list(self.agent.ANY_BINS[cls])
        # 已经夹住积木时不要扭转腕部，避免积木在爪间转动。
        dest[4] = jaw
        raised = [dest[0],80,60,50,jaw]
        self.move(ctrl,raised,1400)
        # 大臂转到料筐角度带负载，给足时间避免半路被判定未到位。
        self.move(ctrl,dest,1900)
        self.clamp(ctrl,False)
        self.move(ctrl,raised,1250)
        self.move(ctrl,[85,80,60,50,jaw],1300)
        self.move(ctrl,self.cfg['observe'],1450,8)
        if stack_path and self.cfg['observe'] == [83,124,2,1,90]:
            # Approach the stack view from below to take up shoulder backlash.
            self.move(ctrl,[83,126,2,1,90],900,8)
        ctrl._wait(.45)
        self.moving = False

    def run(self, ctrl, name):
        ctrl.auto_cycles = 0
        ctrl.last_error = None
        ctrl.last_sort = None
        try:
            self.check(ctrl)
            if name == 'white_view':
                self.phase = '恢复白区观察位'
                self.moving = True
                self.snapshot = 0, {}
                self.move(ctrl,self.cfg['observe'],2000,8)
                if self.cfg.get('empty_view_px') and self.cfg['observe']==[83,124,2,1,90]:
                    self.move(ctrl,[83,126,2,1,90],900,8)
                return
            if name == 'white_red_once':
                from .stack import run_stack
                return run_stack(self,ctrl,red_once=True)
            if name == 'white_stack':
                from .stack import run_stack
                return run_stack(self,ctrl)
            auto = name == 'white_auto'
            # 先按积木朝向转腕；夹空后沿径向 ±6mm 自校正，再退回 90° 兜底。
            # trial 为相对当前模型落点的径向位移，force 为强制腕角，dz 为高度微调。
            plans = ([(0.0,None,0),(-6.0,None,0),(6.0,None,0)] if auto else
                     [(0.0,None,0),(-6.0,None,0),(6.0,None,0),
                      (0.0,90,0),(-5.0,90,0),(5.0,90,0),(0.0,90,-4)])
            if not hasattr(self,'learned_radial'):
                self.learned_radial = {}
            for _ in range(10 if auto else 1):
                for trial, force, dz in plans:
                    self.learned_radial = getattr(self,'learned_radial',{})
                    data = self.acquire(ctrl,auto)
                    jaw = 90 if force is not None else self.jaw_angle(data)
                    bucket = int(round(jaw/15.0))*15
                    radial = self.learned_radial.get(bucket,0.0) + trial
                    item = dict(data)
                    self.cycle(ctrl,item,drop=dz,force_jaw=force,radial=radial)
                    self.phase = '核对原抓取位置'
                    # A disappearing target is evidence of removal, not proof of bin arrival.
                    start = time.monotonic()
                    frames = set()
                    left = False
                    while time.monotonic()-start < 4:
                        self.check(ctrl)
                        stamp, view = self.snapshot
                        if stamp > start and view.get('outline') and not view.get('error'):
                            frames.add(view['frame_id'])
                            if any(math.dist(a['xy_mm'],data['xy_mm']) < 18 for a in view['_obstacles']):
                                left = True
                                break
                            if len(frames)>=3:
                                break
                        ctrl._wait(.12)
                    else:
                        raise ValueError('无法复核原位置，停止连续分拣')
                    if left:
                        if len(plans) > 1:
                            self.phase = '夹空了，沿径向换点重试'
                            continue
                        raise ValueError('原位置仍有目标，请检查夹爪和投放情况')
                    if abs(radial) > .5:
                        # 成功后记住该腕角桶的径向修正，下次同角度直接命中。
                        self.learned_radial[bucket] = radial
                        self.agent.log('自学习：腕角 %d° 径向修正 %+.1fmm' % (bucket, radial))
                    ctrl.auto_cycles += 1
                    ctrl.last_sort = dict(ok=True, class_id=data['class_id'], xy_mm=data['xy_mm'],
                                          label=self.agent.SORT_LABELS[data['class_id']], removed=True)
                    break
        except self.agent.StopRequested:
            ctrl.last_sort = dict(ok=False,error='已停止继续下发动作')
            raise
        except Exception as e:
            ctrl.last_sort = dict(ok=False,error=str(e))
            raise
        finally:
            self.moving = False
            self.phase = ''
