"""White mat sorting on the board. Only an explicit action can request motion."""
import math
import threading
import time

from .detector import Detector, MODEL, config, cv2, np
from .kinematics import corner_weight, plan

ACTIONS = {'white_view', 'white_once', 'white_auto', 'white_gesture', 'sort_any'}


def same_target(a, b):
    return (a and b and a.get('reachable') and b.get('reachable')
            and a['class_id'] == b['class_id']
            and bool(a.get('near_offset_mm')) == bool(b.get('near_offset_mm'))
            and ('forward_mm' in a) == ('forward_mm' in b)
            and math.dist(a['xy_mm'], b['xy_mm']) < 5)


def representative_target(samples):
    """Select the observed point with minimum total distance to the others."""
    return min(samples, key=lambda a: sum(math.dist(a['xy_mm'], b['xy_mm']) for b in samples))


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
                   if old['class_id'] == item['class_id']
                   and math.dist(old['xy_mm'], item['xy_mm']) < 5]
        if not matches:
            continue
        display = dict(item)
        if item['confidence'] < .65 or not any(m['confidence'] >= .65 for m in matches):
            display['reachable'] = False
            if item.get('reason') in (None, '置信度不足'):
                display['reason'] = '边缘类别待确认，仅预览'
        confirmed.append(display)
    # 预览和连续分拣都按底座距离排列，包括正在等待间距复核的目标。
    from .guards import priority
    confirmed.sort(key=lambda item: priority(item,data['detections'],None))
    history[:] = (history + [candidates])[-2:]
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
        self.last_poll_gap = 0
        self.snapshot = (0, {})
        self.phase = ''
        self.moving = False
        self.lock = threading.Lock()
        self.worker = None
        self._model_lock = threading.Lock()
        self._detector = None

    def detector(self):
        with self._model_lock:
            if self._detector is None:
                self._detector = Detector(self.cfg)
            return self._detector

    def preload(self):
        # Load ONNX and compute the reach envelope once, without opening a camera.
        def load():
            start = time.monotonic()
            try:
                self.detector()
                self.agent.log('白区模型预加载完成 %.2fs' % (time.monotonic()-start))
            except Exception as exc:
                self.agent.log('白区预加载失败，打开相机时重试 %s' % exc)
        threading.Thread(target=load, name='white-preload', daemon=True).start()

    def status(self, online):
        now = time.monotonic()
        if online:
            if now-self.last_poll > 3:
                self.last_poll_gap = now
            self.last_poll = now
            with self.lock:
                if self.worker is None or not self.worker.is_alive():
                    self.worker = threading.Thread(target=self.watch, daemon=True)
                    self.worker.start()
        stamp, data = self.snapshot
        fresh = online and not self.moving and 0 <= now-stamp < 1.6
        data = {k: v for k, v in data.items() if k != "_obstacles"}
        return dict(data if fresh else {}, model=MODEL, fresh=fresh, phase=self.phase,
                    stack_auto=True, auto_return=True,
                    enabled=self.cfg['motion_enabled'], moving=self.moving,
                    age_ms=int(1000*(now-stamp)) if fresh else None)

    def watch(self):
        from .stack import Stack, SceneCheck
        from .review import Review
        review = Review()
        scene = SceneCheck()
        stack = Stack()
        detector = None
        previous = None
        history = []
        last = 0
        while True:
            if self.moving or time.monotonic()-self.last_poll > 4:
                stack = Stack()
                scene = SceneCheck()
                previous = None
                history.clear()
                review = Review()
                time.sleep(.06 if self.moving else .2)
                continue
            try:
                if detector is None:
                    detector = self.detector()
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
                    history.clear()
                    review = Review()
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
                        review = Review()
                    last = stamp
                    from .sort_recovery import preview_paths
                    preview_paths(self,data)
                    view = confirmed_view(data, history)
                    view['pose'] = data.get('pose')
                    # Feedback must not trigger another inference or interrupt sorting.
                    try:
                        review.update(view, im, frame, detector, stamp, allow_retry=False)
                    except Exception as exc:
                        review = Review()
                        view['review_error'] = str(exc)
                    if not self.moving:
                        self.snapshot = stamp, view
                # Inference already spans multiple camera frames. The seq guard
                # above throttles polling when the camera has not advanced.
            except Exception as e:
                stack = Stack()
                scene = SceneCheck()
                history.clear()
                review = Review()
                self.snapshot = time.monotonic(), {'error':str(e), 'detections':[]}
                time.sleep(.6)

    def check(self, ctrl):
        if ctrl._stop.is_set():
            raise self.agent.StopRequested()
        if self.agent.GCONTROL.enabled or getattr(getattr(self.agent,'VCONTROL',None),'enabled',False):
            raise ValueError('请先关闭手势和语音控制')
        if not self.cfg['motion_enabled']:
            raise ValueError('白区标定为仅预览')

    def verify(self, ctrl, q, tolerance=8):
        if self.agent.DRY_RUN:
            return
        arm = ctrl._ensure_arm()
        for i, target in enumerate(q,1):
            self.check(ctrl)
            # 1 号舵机（底座）负载大、回差明显，单独放宽到 10°，避免误中止
            limit = 10 if i == 1 else tolerance
            for _ in range(3):
                val = arm.Arm_serial_servo_read(i)
                if val is not None and abs(target-val) <= limit:
                    break
                ctrl._wait(.07)
            else:
                raise ValueError('%d 号舵机反馈 %s°，目标 %d°，已中止' % (i,val,target))

    def move(self, ctrl, q, ms=1100):
        self.check(ctrl)
        if len(q)!=5 or not all(0<=x<=180 for x in q):
            raise ValueError('姿态超出关节限位')
        ctrl._move(q,ms)
        ctrl._wait(.12)
        self.verify(ctrl,q)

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

    def flat_path(self, item):
        if item.get('edge_grip'):
            from .sort_recovery import edge_path
            return edge_path(*item['xy_mm'], self.cfg)
        # 抓取点整体沿底座→目标方向外移，补偿实机偏短（靠近底座）的系统误差。
        px, py = item['xy_mm']
        fwd = self.cfg.get('grasp_forward_mm', 0) - item.get('near_offset_mm', 0)
        if fwd:
            radius = math.hypot(px, py)
            if radius > 1:
                px, py = px + fwd*px/radius, py + fwd*py/radius
        return plan(px, py, self.cfg)

    def cycle(self, ctrl, item, stack_path=None):
        from .stack import matches
        cls = item['class_id']
        path = stack_path or self.flat_path(item)
        if not path or cls not in self.agent.ANY_BINS:
            raise ValueError('抓取或料筐位置无效')
        self.verify(ctrl,self.cfg.get('settled_observe',self.cfg['observe']),3)
        stamp, current = self.snapshot
        gesture = getattr(ctrl, 'current', None) == 'white_gesture'
        if stack_path or gesture or getattr(ctrl,'current',None) in ('white_auto','white_once','sort_any'):
            from .stack import SceneCheck, SceneChanged
            current_item = current.get('stack',{})
            scene_stamp,reference = getattr(self,'last_scene',(None,None))
            match = matches(item,current_item) if stack_path else any(
                same_target(item, obj) for obj in current.get('detections', []))
            if (scene_stamp!=stamp or not current_item.get('steady') or not match
                    or time.monotonic()-stamp>1.6 or not current.get('outline') or current.get('error')):
                raise SceneChanged()
            if gesture and stack_path:
                from .gesture_sort import isolated_stack
                if not isolated_stack(current):
                    raise SceneChanged()
            jpeg = self.agent.vision_frame()
            image = cv2.imdecode(np.frombuffer(jpeg,np.uint8),cv2.IMREAD_COLOR) if jpeg else None
            if (image is None or image.shape!=(480,640,3) or time.monotonic()-stamp>1.6
                    or SceneCheck.changed(reference,SceneCheck.thumbnail(image))):
                raise SceneChanged()
            self.check(ctrl)
            if gesture:
                from .gesture_sort import check_page
                check_page(self)
        elif time.monotonic()-stamp>1.2 or not same_target(item,current):
            raise ValueError('目标已变化，取消抓取')
        if not stack_path and item.get('near_offset_mm'):
            item = next(obj for obj in current['detections'] if same_target(item, obj))
            path = self.flat_path(item)
            if not path:
                raise ValueError('近侧轨迹失效')
        self.moving = True
        self.snapshot = 0, {}
        self.phase = '正在抓取' + self.agent.SORT_LABELS[cls]
        self.clamp(ctrl,False)
        # Travel above the mat first. Rotate only while raised.
        high = [path['pick'][0],80,60,50,90]
        self.move(ctrl,high,1450)
        self.move(ctrl,path['above'],1450)
        if "." in __package__:
            from ..sort_feed import target_log
        else:
            from sort_feed import target_log
        target_log(self.agent.log, item, current)
        self.agent.log('白区抓取 xy=%s 目标=%s' % (item['xy_mm'], path['pick']))
        diagonal = bool(stack_path or item.get("near_offset_mm")) or corner_weight(*item['xy_mm'], self.cfg) > .4
        # Only the calibrated far-right trajectory has a validated lift waypoint.
        far_right = (path['pick'] == [76, 4, 61, 92, 90] and
                     path['above'] == [76, 20, 46, 95, 90])
        self.move(ctrl,path['pick'],1350 if diagonal or far_right else 900)
        self.clamp(ctrl,True, gentle=diagonal or far_right)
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
        from .grip_check import confirm_lift
        confirm_lift(self,ctrl,high,stack_path,cls,path['above'])
        self.move(ctrl,high,1350)
        self.phase = '正在向料筐投放'
        dest = list(self.agent.ANY_BINS[cls])
        raised = [dest[0],80,60,50,90]
        self.move(ctrl,raised,1400)
        self.move(ctrl,dest,1300)
        self.clamp(ctrl,False)
        self.move(ctrl,raised,1250)
        self.move(ctrl,[85,80,60,50,90],1300)
        self.observe_pose(ctrl, compensate=bool(stack_path or self.cfg.get('empty_view_px')))
        self.moving = False

    def check_view(self, ctrl):
        from .guards import alignment
        from .geometry import find_mat
        self.phase = '核对白区观察位'
        previous = None
        last = (self.agent._vision_health() or {}).get('frame_count')
        reason = '未收到连续新帧'
        for _ in range(8):
            ctrl._wait(.1)
            self.check(ctrl)
            health = self.agent._vision_health() or {}
            seq = health.get('frame_count')
            if health.get('status') != 'READY' or seq is None:
                raise ValueError('观察位相机未就绪')
            if seq == last:
                continue
            last = seq
            jpeg = self.agent.vision_frame()
            im = cv2.imdecode(np.frombuffer(jpeg,np.uint8),cv2.IMREAD_COLOR) if jpeg else None
            if im is None:
                raise ValueError('观察位取帧失败')
            try:
                corners = find_mat(im,self.cfg,diagnose_drift=True).corners
                pose = alignment(corners,self.cfg)
                delta = pose['error_px']
                if not pose['ok']:
                    raise ValueError('白框偏离观察位 %.1f 像素' % delta)
                if previous is not None and np.linalg.norm(corners-previous,axis=1).max() < 6:
                    self.agent.log('观察位连续两帧通过，最大角点偏差 %.1f px' % delta)
                    return None
                previous = corners
            except ValueError as exc:
                previous = None
                reason = str(exc)
        return reason

    def observe_pose(self, ctrl, duration=2000, compensate=True):
        self.phase = '回到白区观察位'
        self.moving = True
        self.snapshot = 0, {}
        self.move(ctrl,self.cfg['observe'],duration)
        if compensate and self.cfg.get('settled_observe'):
            # Approach the calibrated view from below to take up shoulder backlash.
            self.move(ctrl,self.cfg['settled_observe'],900)
            if self.cfg.get('empty_view_px') and not self.agent.DRY_RUN:
                for attempt in range(2):
                    ctrl._wait(.25)
                    reason = self.check_view(ctrl)
                    if not reason:
                        return
                    if (reason.startswith('白框偏离观察位') and
                            ctrl.current in ('white_once','white_auto','white_stack','white_view')):
                        from .auto_align import correct_return
                        return correct_return(self, ctrl)
                    if attempt:
                        raise ValueError('观察位复核失败，停止取件：'+reason)
                    self.agent.log('观察位首次复核失败，重新靠位一次 '+reason)
                    self.phase = '重新对准白区观察位'
                    self.move(ctrl,self.cfg['observe'],900)
                    self.move(ctrl,self.cfg['settled_observe'],900)

    def run(self, ctrl, name):
        self.align_started = time.monotonic()
        ctrl.auto_cycles = 0
        ctrl.last_error = None
        ctrl.last_sort = None
        try:
            self.check(ctrl)
            if name in ('white_once','white_auto','white_stack'):
                from .sort_recovery import prepare_view
                prepare_view(self,ctrl)
            if name == 'white_gesture':
                from .gesture_sort import run_gesture
                return run_gesture(self, ctrl)
            if name == 'white_view':
                self.observe_pose(ctrl, compensate=bool(self.cfg.get('empty_view_px')))
                return
            if name == 'white_red_once':
                from .stack import run_stack
                return run_stack(self,ctrl,red_once=True)
            if name == 'white_stack':
                from .stack import run_stack
                return run_stack(self,ctrl)
            from .gesture_sort import run_flat
            return run_flat(self, ctrl, auto=name == 'white_auto')
        except self.agent.StopRequested:
            ctrl.last_sort = dict(ok=False,error='已停止继续下发动作')
            raise
        except Exception as e:
            from .gesture_sort import ConfirmContinue
            ctrl.last_sort = dict(ok=False,error=str(e))
            if isinstance(e, ConfirmContinue):
                resume = 'white_auto' if name=='white_gesture' else 'white_once' if name=='sort_any' else name
                ctrl.last_sort.update(confirm_id=str(time.time_ns()), resume=resume)
            # Never undo the calibrated shoulder approach on a failed check.
            raise
        finally:
            self.moving = False
            self.phase = ''
