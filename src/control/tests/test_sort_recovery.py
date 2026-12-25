import time
from unittest.mock import Mock, patch

import pytest

from src.control.white_sort import Workspace, sort_recovery


def test_far_cube_uses_checked_path_only_when_isolated():
    ws = Workspace(Mock())
    obj = dict(xy_mm=[-47,307.8], class_id='recyclable', confidence=.904,
               bbox_px=[70,20,144,146],reachable=True)
    assert not ws.flat_path(obj)
    for isolated in (False, True):
        item = obj.copy()
        data = dict(detections=[item] if isolated else [item,obj.copy()],
                    stack=dict(raw=1,layers=1,steady=True))
        sort_recovery.preview_paths(ws,data)
        assert item['reachable'] == isolated
        if isolated:
            assert 12 <= item['forward_mm'] < 15
            assert ws.flat_path(item)


@pytest.mark.parametrize('case', ['ok','shift','closed','large','stale','offline'])
def test_return_only_on_confirmed_small_drift(case):
    ws = Workspace(Mock(DRY_RUN=False))
    ctrl = Mock()
    now = time.monotonic()
    ws.check = Mock()
    ws.observe_pose = Mock()
    ws.last_poll = now if case!='offline' else now-5
    ws.align_started = now
    ws.snapshot = (now-3 if case=='stale' else now,
                   dict(pose=dict(ok=case=='ok'),outline=[[1,2]],stack=dict(steady=True)))
    ctrl._ensure_arm.return_value.Arm_serial_servo_read.side_effect = [
        85,128,2,1,89,110 if case=='closed' else 59]
    frames = [dict(ok=False,error_px=55 if case=='large' else 51)] * 3
    with patch.object(sort_recovery,'measure',return_value=frames):
        if case in ('ok','shift'):
            sort_recovery.prepare_view(ws,ctrl)
        else:
            with pytest.raises(ValueError):
                sort_recovery.prepare_view(ws,ctrl)
    if case=='shift':
        ws.observe_pose.assert_called_once_with(ctrl,compensate=True)
        assert ws.snapshot == (0,{})
    else:
        ws.observe_pose.assert_not_called()

def far_view():
    obj = dict(xy_mm=[-7.8,318.4], class_id='hazardous', confidence=.915,
               bbox_px=[210,2,124,119],reachable=True)
    return dict(detections=[obj], outline=[[1,2]], pose=dict(ok=True),
                stack=dict(raw=1,layers=1,steady=True))


@pytest.mark.parametrize('case', ['edge','neighbor','stack','blocked','uncertain','side','cut','pose','small'])
def test_far_edge_path(case):
    ws = Workspace(Mock())
    view = far_view()
    obj = view['detections'][0]
    if case=='neighbor':
        view['detections'].append(obj.copy())
    elif case=='stack':
        view['stack']['raw']=2
    elif case=='blocked':
        view['stack']['blocked']=True
    elif case=='uncertain':
        obj['confidence']=.82
    elif case=='side':
        obj['bbox_px'][0]=1
    elif case=='cut':
        obj['bbox_px'][1]=0
    elif case=='pose':
        view['pose']['ok']=False
    elif case=='small':
        obj['bbox_px'][3]=60
    assert not ws.flat_path(obj)
    sort_recovery.preview_paths(ws,view)
    assert obj['reachable'] == (case=='edge')
    if case=='edge':
        assert obj['forward_mm']==8
        assert ws.flat_path(obj)['pick']==[90,4,65,86,90]


def test_return_limit_is_50_for_every_direction():
    from src.control.white_sort.geometry import rectify
    from src.control.white_sort.guards import alignment
    cfg = Workspace(Mock()).cfg
    ref = rectify(cfg['return_view_px'])
    for dx, error, allowed in [(9,40.58,True),(9,50,True),(9,50.01,False),(-9,50,True),(-9,50.01,False)]:
        corners = ref + [dx,18.8]
        corners[0] = ref[0] + [0,error]
        assert alignment(corners,cfg)['limit_px'] == 50
        assert alignment(corners,cfg)['ok'] == allowed


@pytest.mark.parametrize('success',[True,False])
def test_edge_empty_replans_from_fresh_frames(success):
    from src.control.white_sort import gesture_sort
    from src.control.white_sort.grip_check import EmptyGrip
    ws = Workspace(Mock(ANY_BINS={'hazardous':[]},SORT_LABELS={'hazardous':'红'}))
    ctrl = Mock(current='white_once',auto_cycles=0)
    ws.check = Mock()
    ws.cycle = Mock(side_effect=[EmptyGrip(), None if success else EmptyGrip()])
    feeds = []
    for y in [318.4,317.1]:
        frames = []
        for i in range(3):
            v=far_view()
            v['detections'][0]['xy_mm'][1]=y
            v['_obstacles']=v['detections']
            sort_recovery.preview_paths(ws,v)
            frames.append(v)
        feeds.append(iter(frames))
    with patch.object(gesture_sort,'frames',side_effect=feeds), patch.object(gesture_sort,'verify_removal',return_value=None):
        if success:
            gesture_sort.run_flat(ws,ctrl)
        else:
            with pytest.raises(gesture_sort.ConfirmContinue,match='连续两次'):
                gesture_sort.run_flat(ws,ctrl)
    assert [c.args[1]['xy_mm'][1] for c in ws.cycle.call_args_list] == [318.4,317.1]
    assert ctrl.auto_cycles==int(success)

@pytest.mark.parametrize('y,forward', [(323.3,3),(324.2,2),(325.5,1),(326.,0),(328.,0),(330.,None)])
def test_edge_search_follows_measured_coordinate(y,forward):
    ws = Workspace(Mock())
    v = far_view()
    obj = v['detections'][0]
    obj.update(xy_mm=[1.1,y],bbox_px=[229,1,145,102],confidence=.945)
    if not ws.flat_path(dict(obj,near_offset_mm=15)):
        obj.update(reachable=False,reason='超出关节可达范围')
    sort_recovery.preview_paths(ws,v)
    assert obj['reachable'] == (forward is not None)
    if forward is not None:
        assert obj['forward_mm'] == forward
        assert 'reason' not in obj and ws.flat_path(obj)


@pytest.mark.parametrize('reason', ['中心在白框外','相邻积木过近','目标尺寸异常'])
def test_edge_search_does_not_override_exclusions(reason):
    ws = Workspace(Mock())
    v = far_view()
    obj = v['detections'][0]
    obj.update(xy_mm=[1.1,325.5],reachable=False,reason=reason)
    sort_recovery.preview_paths(ws,v)
    assert not obj['reachable'] and obj['reason']==reason


def clipped_view(ws,x,y):
    view = far_view()
    obj = view['detections'][0]
    obj.update(xy_mm=[x,y],bbox_px=[238,1,147,90],confidence=.942,
               reachable=False,reason='超出关节可达范围')
    sort_recovery.preview_paths(ws,view)
    view['_obstacles'] = view['detections']
    return view


def test_resume_continuous_reaches_descent_with_recorded_frames():
    from src.control.white_sort import gesture_sort, cv2, np
    from src.control.white_sort.stack import SceneCheck
    from src.control.white_sort.geometry import rectify
    from src.control.white_sort.kinematics import calibrated, fk
    ws = Workspace(Mock(ANY_BINS={'hazardous':[46,39,39,46,89]},
                        SORT_LABELS={'hazardous':'红'},DRY_RUN=True))
    ctrl = Mock(current='white_auto',auto_cycles=0)
    frames = [clipped_view(ws,x,y) for x,y in [(2.6,328.3),(2.8,328.3),(2.8,328.7)]]
    im = np.zeros((480,640,3),np.uint8)
    ws.agent.vision_frame.return_value = cv2.imencode('.jpg',im)[1].tobytes()
    ws.check,ws.move,ws.clamp,ws.observe_pose = Mock(),Mock(),Mock(),Mock()
    stamp = time.monotonic()
    ws.snapshot = stamp,frames[-1]
    ws.last_scene = stamp,SceneCheck.thumbnail(im)
    mat = Mock(corners=rectify(ws.cfg['return_view_px']))
    with patch.object(gesture_sort,'frames',return_value=iter(frames)), \
            patch('src.control.white_sort.geometry.find_mat',return_value=mat), \
            patch.object(gesture_sort,'verify_removal',side_effect=InterruptedError):
        with pytest.raises(InterruptedError):
            gesture_sort.run_flat(ws,ctrl,auto=True)
    obj = frames[-1]['detections'][0]
    assert obj['edge_grip']
    path = ws.flat_path(obj)
    assert [c.args[1] for c in ws.move.call_args_list[1:4]] == [path['above'],path['pick'],path['above']]
    assert ws.clamp.call_args_list[1].args[1] is True
    gx,gy,z,model,_ = calibrated(*obj['xy_mm'],ws.cfg)
    px,py,pz = fk(path['pick'],model)
    assert z <= pz <= 21
    assert (px-gx)**2+(py-gy)**2 <= 3.5**2
    assert all(4<=q<=176 for pose in path.values() for q in pose)


@pytest.mark.parametrize('case',['too_far','neighbor','low_score','too_short','blocked','unstable','bad_pose'])
def test_shallow_edge_requires_isolated_stable_cube(case):
    ws = Workspace(Mock())
    v = far_view()
    obj = v['detections'][0]
    obj.update(xy_mm=[2.8,328.7],bbox_px=[238,1,147,90],reachable=False,reason='超出关节可达范围')
    if case=='too_far': obj['xy_mm'][1]=330.1
    if case=='neighbor': v['detections'].append(obj.copy())
    if case=='low_score': obj['confidence']=.8
    if case=='too_short': obj['bbox_px'][3]=80
    if case=='blocked': v['stack']['blocked']=True
    if case=='unstable': v['stack']['steady']=False
    if case=='bad_pose': v['pose']['ok']=False
    sort_recovery.preview_paths(ws,v)
    assert not obj['reachable'] and not obj.get('edge_grip')
