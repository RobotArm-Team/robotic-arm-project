"""Read-only projection of actual white-zone runs. Never starts a camera or moves an arm."""
import json
import os
import re
import threading
import time
from datetime import datetime, timezone, timedelta

ZONE = timezone(timedelta(hours=8))
ACTIONS = {'白区连续分拣', '白区单次分拣', '剪刀手连续分拣', '逐层分拣'}
FIELDS = ('class_id', 'confidence', 'frame_id', 'bbox_px', 'center_px')
LOCK = threading.Lock()


def target_log(log, item, current):
    try:
        obj = {key: item.get(key) for key in FIELDS}
        if obj['frame_id'] == current.get('frame_id'):
            obj['inference_ms'] = current.get('inference_ms')
        log('分拣目标 ' + json.dumps(obj, default=float, allow_nan=False))
    except Exception:
        pass  # telemetry must never interrupt motion


def error_type(message):
    for pattern, code in [('置信|可信', 'LOW_CONFIDENCE'), ('超时|Timeout', 'ARM_TIMEOUT'),
                          ('越界|可达|超出范围', 'OUT_OF_BOUNDS'), ('相机|摄像|服务', 'SERVICE_UNAVAILABLE'),
                          ('观察位|白框|偏移|定位', 'ALIGNMENT'), ('夹|抓取|积木', 'GRAB_FAILED')]:
        if re.search(pattern, message):
            return code
    return 'ACTION_FAILED'


class Journal:
    def __init__(self):
        self.pos = 0
        self.real = False
        self.active = None
        self.target = None
        self.runs = {}

    def finish(self, stamp, error=None, code=None):
        if self.active:
            self.active.update(end=stamp, error=error, code=code, change=self.pos,
                               status='FAILED' if error else 'SUCCEEDED')
            self.active = None

    def consume(self, line):
        stamp = int(datetime.strptime(line[:19], '%Y-%m-%d %H:%M:%S').replace(tzinfo=ZONE).timestamp())
        msg = line[20:]
        if msg.startswith('robot_agent 启动 '):
            self.finish(None, '服务重启前未记录结束', 'SERVICE_UNAVAILABLE')
            self.real = 'dry_run=False' in msg
        elif self.real and msg.startswith('开始动作 '):
            self.finish(None, '缺少结束记录', 'INTERRUPTED')
            label = msg.split(' ', 1)[1]
            if label in ACTIONS:
                key = 'arm-%x-%x' % (stamp, self.pos)
                self.target = None
                self.active = dict(id=key, label=label, start=stamp, change=self.pos,
                                   status='EXECUTING', picks=[], retries=0)
                self.runs[key] = self.active
        elif self.active:
            run = self.active
            picks = run['picks']
            label = run['label']
            if msg == '动作完成 ' + label:
                self.finish(stamp)
            elif msg.startswith('动作失败 ' + label):
                reason = msg.partition(' -> ')[2] or msg
                self.finish(stamp, reason[:500], error_type(reason))
            elif msg == '动作被停止 ' + label:
                self.finish(stamp, msg, 'STOPPED')
            elif msg.startswith('分拣目标 '):
                self.target = json.loads(msg.split(' ', 1)[1])
            elif msg.startswith('白区抓取 xy='):
                xy, pose = msg.split('xy=')[1].split(' 目标=')
                x, y = json.loads(xy)
                picks.append(dict(x=x, y=y, pose=pose, at=stamp, target=self.target, result='ATTEMPTED'))
                self.target = None
            elif msg.startswith('重抓进入动作复核'):
                run['retries'] += 1
            elif picks and '检测到空夹' in msg:
                picks[-1]['result'] = 'EMPTY'
            elif picks and msg == '分拣复核 已移走':
                picks[-1]['result'] = 'REMOVED'
            else:
                return
            run['change'] = self.pos

    def read(self, path, after):
        if os.path.getsize(path) < self.pos:
            self.__init__()
        with open(path, 'rb') as stream:
            stream.seek(self.pos)
            for raw in stream:
                if not raw.endswith(b'\n'):
                    break
                self.pos += len(raw)
                try:
                    self.consume(raw.decode('utf8').strip('\0\r\n'))
                except (ValueError, IndexError):
                    continue
        if after > self.pos:
            after = 0
        return dict(offset=self.pos, runs=[r for r in self.runs.values() if r['change'] > after])


journal = Journal()


def feed(agent, after):
    with LOCK:
        data = journal.read(agent.LOG_PATH, after)
        data.update(busy=agent.CTRL.state()['busy'], dry=agent.DRY_RUN,
                    camera='RUNNING' if agent.vision_running() else 'STOPPED', recognition=False)
        if agent.WHITE and not agent.DRY_RUN:
            stamp, frame = agent.WHITE.snapshot
            if not agent.WHITE.moving and 0 <= time.monotonic() - stamp < 1.6:
                data.update(recognition=True, sample=int(time.time()//10),
                            preview=[{key: obj.get(key) for key in FIELDS}
                                     for obj in frame.get('detections', [])])
        return json.loads(json.dumps(data, default=float))
