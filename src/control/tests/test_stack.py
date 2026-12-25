from unittest.mock import patch
import numpy as np

from src.control.white_sort.stack import Stack, trajectory, matches
from src.control.white_sort.detector import config


def test_separate_floor_cubes_vs_stacked_faces():
    from src.control.white_sort.stack import separate_cubes
    blue = dict(xy_mm=[11,271.8], bbox_px=[248,67,178,178], confidence=.92, reachable=True)
    red = dict(xy_mm=[-1.6,201.4], bbox_px=[219,288,167,192], confidence=.94, reachable=True)
    data = dict(outline=[[1,1]], detections=[blue, red])
    with patch('src.control.white_sort.stack.estimate', return_value=2):
        result = Stack().observe(np.full((480,640,3),210,np.uint8), data,config(),1)
    assert result['layers']==1 and not result['blocked'] and not result['ready']
    red.update(xy_mm=[-19.9,243.7],bbox_px=[132,154,174,190],
               reachable=False,reason='相邻积木过近')
    assert separate_cubes(data,config()) and not red['reachable']
    red.update(bbox_px=[240,215,174,190],xy_mm=[10,230])
    assert not separate_cubes(data,config())
    red.update(bbox_px=[219,288,167,192],confidence=.4)
    assert not separate_cubes(data,config())


def test_near_four_layer_seams_and_occlusion():
    from src.control.white_sort.stack import tall_profile
    img = np.full((480,640,3),210,np.uint8)
    img[25:390,160:330] = 60
    lines = np.float32([[[159,153,259,145]], [[322,226,196,236]], [[207,328,266,323]]])
    with patch('cv2.createLineSegmentDetector') as detector:
        detector.return_value.detect.return_value = (lines,)
        profile = tall_profile(img,'unknown',[])
        assert profile[0]==4 and 320<profile[1]<324
    img[60:310,60:115] = 50
    result = Stack().observe(img,dict(outline=[[1,1]],detections=[]),config(),1)
    assert result['blocked'] and not result['ready']


def test_dynamic_reload_and_unexpected_height():
    from unittest.mock import Mock
    from src.control.white_sort.stack import run_stack
    import pytest
    layers = [2,4]
    clock = [0.]
    ctrl = Mock(auto_cycles=0)
    ws = Mock(cfg=config())
    def advance(dt):
        clock[0] += dt
        assert clock[0] < 40
        ws.last_poll = clock[0]
        n = layers[ws.cycle.call_count]
        item = dict(raw='unknown') if not n else dict(
            layers=n,ready=True,xy_mm=[0,238],top='other')
        ws.snapshot = clock[0], dict(stack=item,outline=[[1,1]],frame_id=clock[0],detections=[])
        item['steady'] = True
    advance(0)
    ctrl._wait.side_effect = advance
    with patch('src.control.white_sort.stack.time.monotonic',side_effect=lambda:clock[0]):
        with pytest.raises(ValueError, match='30'):
            run_stack(ws,ctrl)
    ws.cycle.assert_called_once()


def test_scene_change_resets_stability():
    from src.control.white_sort.stack import SceneCheck
    scene = SceneCheck()
    image = np.zeros((480,640,3),np.uint8)
    assert not scene.update(image,1)
    assert scene.update(image,1.5)
    image[30:180,200:340] = 160
    assert not scene.update(image,2)
    assert not scene.update(image,5)


def test_same_stack_retries_once_then_requires_confirmation():
    from unittest.mock import Mock
    from src.control.white_sort.stack import run_stack
    import pytest
    clock = [0.]
    ctrl = Mock(auto_cycles=0)
    ws = Mock(cfg=config())
    def advance(dt):
        clock[0] += dt
        ws.last_poll = clock[0]
        item = dict(layers=2,ready=True,steady=True,xy_mm=[0,238],top='other')
        ws.snapshot = clock[0],dict(stack=item,outline=[[1,1]],frame_id=clock[0],detections=[])
    advance(0)
    ctrl._wait.side_effect = advance
    with patch('src.control.white_sort.stack.time.monotonic',side_effect=lambda:clock[0]):
        with pytest.raises(ValueError,match='重试后'):
            run_stack(ws,ctrl)
    assert ws.cycle.call_count == 2


def test_last_blue_cube_shifted_after_second_pick():
    s = Stack()
    img = np.full((480,640,3),200,np.uint8)
    item = dict(class_id='recyclable',confidence=.94,bbox_px=[234,166,168,206],
                reachable=True,xy_mm=[7.0,234.8])
    data = dict(outline=[[1,1]],detections=[item])
    with patch('src.control.white_sort.stack.estimate',return_value=1):
        for i in range(5):
            result = s.observe(img,data,config(),i)
        assert result['ready'] and result['xy_mm']==item['xy_mm']
        assert result['top']=='recyclable'
        item['xy_mm']=[15,234.8]
        for i in range(5,10):
            assert not s.observe(img,data,config(),i)['ready']
        data['detections'].append(item.copy())
        assert not s.observe(img,data,config(),10)['ready']


def test_four_picks_then_verify_empty():
    from unittest.mock import Mock
    from src.control.white_sort.stack import run_stack
    ctrl = Mock(auto_cycles=0)
    ws = Mock(cfg=config())
    labels = ['kitchen','other','hazardous','recyclable']
    clock = [0.]
    def advance(dt):
        clock[0] += dt
        ws.last_poll = clock[0]
        i = ws.cycle.call_count
        item = dict(raw='unknown') if i==4 else dict(
            layers=4-i,ready=True,xy_mm=[0,238],top=labels[i])
        item['steady'] = True
        ws.snapshot = clock[0], dict(stack=item,outline=[[1,1]],frame_id=clock[0],detections=[])
    advance(0)
    ctrl._wait.side_effect = advance
    with patch('src.control.white_sort.stack.time.monotonic',side_effect=lambda:clock[0]):
        run_stack(ws,ctrl)
    assert [call.args[1]['class_id'] for call in ws.cycle.call_args_list]==labels
    assert ctrl.auto_cycles==4 and ctrl.last_sort['removed']


def test_three_layer_merged_box():
    from unittest.mock import Mock
    s = Stack()
    img = np.full((480,640,3),200,np.uint8)
    img[280:375,225:348] = 70
    data = dict(outline=[[1,1]],detections=[
        dict(class_id='other',confidence=.95,bbox_px=[161,85,204,230]),
        dict(class_id='other',confidence=.47,bbox_px=[161,0,185,95])])
    detector = Mock()
    detector.predict.return_value = [('other',.88,[161,0,195,210])]
    mat = Mock()
    from src.control.white_sort.geometry import Mat, rectify
    mat.inv = Mat(rectify(config()["corners"]), config()).inv
    # Synthetic seam rows are 40 px below the reference observation pose.
    mat.inv[1] += 40 * mat.inv[2]
    mat.world.return_value = [[0,-41.5]]
    with patch('src.control.white_sort.stack.estimate',return_value=3), \
            patch('src.control.white_sort.stack.tall_profile',return_value=(3,300,215)), \
            patch('src.control.white_sort.stack.find_mat',return_value=mat):
        for i in range(5):
            result = s.observe(img,data,config(),i,detector)
        assert result['layers']==3 and result['top']=='other' and result['ready']
        assert np.all(detector.predict.call_args.args[0][215:]==175)
        mat.inv[1] -= 40 * mat.inv[2]
        mismatch = s.observe(img,data,config(),5,detector)
        assert not mismatch['ready'] and mismatch['projection_error_px'] > 18


def test_fourth_face_does_not_use_merged_class():
    s = Stack()
    img = np.full((480,640,3),200,np.uint8)
    img[280:375,225:348] = 70
    item = dict(class_id='recyclable',confidence=.9,bbox_px=[142,0,227,207])
    data = dict(outline=[[1,1]],detections=[item])
    from unittest.mock import Mock
    detector = Mock()
    detector.predict.return_value = [('recyclable',.80,[127,0,231,112])]
    mat = Mock()
    from src.control.white_sort.geometry import Mat, rectify
    mat.inv = Mat(rectify(config()["corners"]), config()).inv
    # Synthetic seam rows are 40 px below the reference observation pose.
    mat.inv[1] += 40 * mat.inv[2]
    mat.world.return_value = [[0,-41.5]]
    with patch('src.control.white_sort.stack.estimate',return_value='unknown'), \
            patch('src.control.white_sort.stack.tall_profile',return_value=(4,300,215)), \
            patch('src.control.white_sort.stack.apple_match',return_value=.96), \
            patch('src.control.white_sort.stack.find_mat',return_value=mat):
        for i in range(5):
            result = s.observe(img,data,config(),i,detector)
        assert result['layers']==4 and result['top']=='kitchen' and result['ready']
        assert result['detection']['source']=='apple_icon'
        detector.predict.return_value = []
        assert not s.observe(img,data,config(),5,detector)['ready']


def test_final_layer_without_visible_contact_edge():
    s = Stack()
    img = np.full((480,640,3),200,np.uint8)
    item = dict(class_id='kitchen', confidence=.95, bbox_px=[200,155,160,192],
                reachable=True, xy_mm=[-1.1,239.5])
    data = dict(outline=[[1,1]], detections=[item])
    with patch('src.control.white_sort.stack.estimate', side_effect=[2]*5+[1]*6):
        states = [s.observe(img,data,config(),i) for i in range(10)]
        assert not any(v['ready'] for v in states[5:8])
        assert states[-1]['ready'] and states[-1]['xy_mm']==item['xy_mm']
        item['reachable'] = False
        assert not s.observe(img,data,config(),10)['ready']


def test_fixed_station_heights():
    cfg = config()
    poses = [trajectory(0,238,n,cfg) for n in range(1,5)]
    assert all(poses)
    assert len({tuple(p['pick']) for p in poses}) == 4
    assert trajectory(0,238,5,cfg) is None
    assert trajectory(0,265,2,cfg) is None


def test_stack_votes_and_disagreement():
    s = Stack()
    img = np.full((480,640,3),200,np.uint8)
    data = dict(outline=[], detections=[])
    with patch('src.control.white_sort.stack.estimate', return_value=2):
        for i in range(4):
            assert s.observe(img,data,config(),i)['layers']=='unknown'
        result = s.observe(img,data,config(),4)
        assert result['layers']==2 and not result['ready']
        assert s.observe(img,data,config(),10)['layers']=='unknown'
    a = dict(ready=True,layers=2,top='other',xy_mm=[0,238])
    assert matches(a,a)
    for change in [dict(layers=1),dict(top='kitchen'),dict(xy_mm=[5,238]),dict(ready=False)]:
        assert not matches(a,dict(a,**change))


def test_seam_tracking_ignores_shadow_and_moves_with_stack():
    from src.control.white_sort.stack import stack_anchor
    for x in (160, 285, 435):
        im = np.full((480,640,3),210,np.uint8)
        for start, end, value in [(0,120,40),(120,215,95),(215,300,45),(300,371,100)]:
            im[start:end,x-70:x+70] = value
        im[371:,x-70:x+70] = 89
        items = [dict(confidence=.82,bbox_px=[x-70,0,140,120])]
        cx, row, upper, middle = stack_anchor(im,items)
        assert abs(cx-x)<3 and abs(row-300)<5
        assert abs(upper-120)<5 and abs(middle-215)<5
        im[:371,x-70:x+70] = 60
        assert stack_anchor(im,items) is None


def test_height_projection_depends_on_base():
    from src.control.white_sort.height_projection import levels, check_height
    from src.control.white_sort.geometry import Mat, rectify
    cfg = config()
    mat = Mat(rectify(cfg['corners']),cfg)
    near = levels(mat, [0,238], cfg)
    far = levels(mat, [0,285], cfg)
    from src.control.white_sort.height_projection import seam_base
    assert seam_base(mat,near[1],cfg) == [0,238]
    assert seam_base(mat,far[1],cfg) == [0,285]
    assert near[4,1] < 0 and np.all(np.diff(near[:,1]) < 0)
    assert abs(near[1,1]-far[1,1]) > 80
    assert check_height(mat,[0,238],cfg,[260,174,68]) < 8
    assert check_height(mat,[0,285],cfg,[260,174,68]) > 18


def test_two_floor_tops_override_false_four_layer_seams():
    import cv2
    from src.control.white_sort.stack import floor_pair
    from src.control.white_sort.geometry import Mat,rectify
    cfg=config()
    mat=Mat(rectify(cfg['return_view_px']) + [15,-5],cfg)
    im=np.full((480,640,3),215,np.uint8)
    cv2.fillConvexPoly(im,np.int32([[252,30],[258,101],[348,99],[352,35]]),(15,20,175))
    cv2.fillConvexPoly(im,np.int32([[310,178],[225,250],[314,310],[398,235]]),(185,40,10))
    blue=dict(class_id='recyclable',bbox_px=[211,170,204,219],xy_mm=[-1.4,232.1],confidence=.95,reachable=True)
    red=dict(class_id='hazardous',bbox_px=[228,26,139,149],xy_mm=[-4.1,291.7],confidence=.95,reachable=True)
    data=dict(pose=dict(ok=True),outline=[1],detections=[blue,red])
    anchor=(313,276,102,199)
    with patch('src.control.white_sort.stack.find_mat',return_value=mat), \
         patch('src.control.white_sort.stack.stack_anchor',return_value=anchor):
        result=Stack().observe(im,data,cfg,1)
        assert result['layers']==1 and not result['blocked']
        with patch('src.control.white_sort.height_projection.check_height',return_value=9):
            assert not floor_pair(im,data,cfg,anchor)
        assert not floor_pair(im,dict(data,pose=dict(ok=False)),cfg,anchor)
        assert not floor_pair(im,dict(data,detections=[red,dict(blue,reachable=False)]),cfg,anchor)
        assert not floor_pair(im,dict(data,detections=[red,dict(blue,xy_mm=[-1.4,266])]),cfg,anchor)
        assert not floor_pair(np.full_like(im,215),data,cfg,anchor)


def test_projected_tall_stack_must_occlude_far_border():
    import cv2
    from src.control.white_sort.stack import visible_far_border, four_projection
    from src.control.white_sort.geometry import Mat,rectify
    cfg=config()
    mat=Mat(rectify(cfg['return_view_px']) + [15,-5],cfg)
    im=np.full((480,640,3),210,np.uint8)
    cv2.polylines(im,[np.int32(mat.outline())],True,(20,20,20),3)
    assert visible_far_border(im,mat,[0,227],four_projection(cfg))
    im[:80,252:350]=40
    assert not visible_far_border(im,mat,[0,227],four_projection(cfg))
