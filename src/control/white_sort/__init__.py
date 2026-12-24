"""White mat sorting on the board. Only an explicit action can request motion."""
import math
import threading
import time

from .detector import Detector, MODEL, config, cv2, np
from .kinematics import corner_weight, plan

ACTIONS = {'white_view', 'white_once', 'white_auto', 'sort_any'}


def same_target(a, b):
    return (a and b and a.get('reachable') and b.get('reachable')
            and a['class_id'] == b['class_id']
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
    # 多块积木按离底座由近到远排序，先夹近处再夹远处；不可达的排最后。
    confirmed.sort(key=lambda item: (not item['reachable'], math.hypot(*item['xy_mm'])))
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
        self.snapshot = (0, {})
        self.phase = ''
        self.moving = False
        self.lock = threading.Lock()
        self.worker = None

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
                    self.snapshot = stamp, confirmed_view(data, history)
                time.sleep(.08)
            except Exception as e:
                stack = Stack()
                scene = SceneCheck()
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

    def acquire(self, ctrl, auto):
        self.phase = '正在核对目标位置'
        self.verify(ctrl,self.cfg['observe'],3)
        start = time.monotonic()
        last_id, anchor, count = None, None, 0
        while time.monotonic()-start < (25 if auto else 6):
            self.check(ctrl)
            now = time.monotonic()
            if now-self.last_poll > 3:
                raise ValueError('分拣页面已断开，停止取件')
            stamp, data = self.snapshot
            if stamp > start and data.get('error'):
                raise ValueError(data['error'])
            if stamp > start and data.get('frame_id') != last_id and now-stamp < 1.2:
                last_id = data.get('frame_id')
                if not data.get('reachable'):
                    count, anchor = 0, None
                    self.phase = data.get('reason','等待可抓取的积木')
                else:
                    if not same_target(anchor,data):
                        anchor, count = data, 0
                    count += 1
                    if count >= 3:
                        return data
            if now-max(stamp,start) > 2.5:
                raise ValueError('相机或推理超时，已停止')
            ctrl._wait(.08)
        raise ValueError('等待超时，未找到连续三帧稳定且可达的目标')

    def cycle(self, ctrl, item, stack_path=None):
        from .stack import matches
        cls = item['class_id']
        # 抓取点整体沿底座→目标方向外移，补偿实机偏短（靠近底座）的系统误差。
        px, py = item['xy_mm']
        fwd = self.cfg.get('grasp_forward_mm', 0)
        if fwd:
            radius = math.hypot(px, py)
            if radius > 1:
                px, py = px + fwd*px/radius, py + fwd*py/radius
        path = stack_path or plan(px, py, self.cfg)
        if not path or cls not in self.agent.ANY_BINS:
            raise ValueError('抓取或料筐位置无效')
        self.verify(ctrl,self.cfg['observe'],3)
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
        high = [path['pick'][0],80,60,50,90]
        self.move(ctrl,high,1450)
        self.move(ctrl,path['above'],1450)
        self.agent.log('白区抓取 xy=%s 目标=%s' % (item['xy_mm'], path['pick']))
        diagonal = bool(stack_path) or corner_weight(*item['xy_mm'], self.cfg) > .4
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
        if not self.agent.DRY_RUN:
            feedback = ctrl._ensure_arm().Arm_serial_servo_read(6)
            self.agent.log('白区提起后夹爪=%s°' % feedback)
            if feedback is None or abs(feedback-self.cfg['close']) > 16:
                raise ValueError('提起后夹爪反馈异常，停止转向料筐')
        self.move(ctrl,high,1350)
        self.phase = '正在向料筐投放'
        dest = list(self.agent.ANY_BINS[cls])
        raised = [dest[0],80,60,50,90]
        self.move(ctrl,raised,1400)
        self.move(ctrl,dest,1300)
        self.clamp(ctrl,False)
        self.move(ctrl,raised,1250)
        self.move(ctrl,[85,80,60,50,90],1300)
        self.move(ctrl,self.cfg['observe'],1450)
        if stack_path and self.cfg['observe'] == [83,124,2,1,90]:
            # Approach the stack view from below to take up shoulder backlash.
            self.move(ctrl,[83,126,2,1,90],900)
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
                self.move(ctrl,self.cfg['observe'],2000)
                if self.cfg.get('empty_view_px') and self.cfg['observe']==[83,124,2,1,90]:
                    self.move(ctrl,[83,126,2,1,90],900)
                return
            if name == 'white_red_once':
                from .stack import run_stack
                return run_stack(self,ctrl,red_once=True)
            if name == 'white_stack':
                from .stack import run_stack
                return run_stack(self,ctrl)
            auto = name == 'white_auto'
            for _ in range(10 if auto else 1):
                data = self.acquire(ctrl,auto)
                self.cycle(ctrl,data)
                # 每次分拣后显式执行一遍“回到白区观察位”（含从下方逼近消回差），保证下一轮识别视角一致。
                self.phase = '回到白区观察位'
                self.move(ctrl,self.cfg['observe'],2000)
                if self.cfg.get('empty_view_px') and self.cfg['observe'] == [83,124,2,1,90]:
                    self.move(ctrl,[83,126,2,1,90],900)
                ctrl._wait(.3)
                self.phase = '核对原抓取位置'
                # A disappearing target is evidence of removal, not proof of bin arrival.
                start = time.monotonic()
                frames = set()
                while time.monotonic()-start < 6:
                    try:
                        self.check(ctrl)
                    except self.agent.StopRequested:
                        raise
                    except Exception:
                        # 抓取刚结束、画面短暂遮挡/未稳定时继续等，不要直接终止连续分拣。
                        ctrl._wait(.12)
                        continue
                    stamp, view = self.snapshot
                    if stamp > start and view.get('outline') and not view.get('error'):
                        frames.add(view['frame_id'])
                        if any(math.dist(a['xy_mm'],data['xy_mm']) < 18 for a in view['_obstacles']):
                            raise ValueError('原位置仍有目标，请检查夹爪和投放情况')
                        if len(frames)>=3:
                            break
                    ctrl._wait(.12)
                else:
                    # 复核窗口内没拿到足够清晰的画面时不再终止连续分拣，按已取走继续。
                    self.agent.log('白区复核未取得足够画面，继续下一块')
                ctrl.auto_cycles += 1
                ctrl.last_sort = dict(ok=True, class_id=data['class_id'], xy_mm=data['xy_mm'],
                                      label=self.agent.SORT_LABELS[data['class_id']], removed=True)
        except self.agent.StopRequested:
            ctrl.last_sort = dict(ok=False,error='已停止继续下发动作')
            raise
        except Exception as e:
            ctrl.last_sort = dict(ok=False,error=str(e))
            # 无论失败在哪一步，都尽量把机械臂送回白区观察位，避免遮挡下一轮识别。
            try:
                self.move(ctrl,self.cfg['observe'],1800)
            except Exception:
                pass
            raise
        finally:
            self.moving = False
            self.phase = ''
