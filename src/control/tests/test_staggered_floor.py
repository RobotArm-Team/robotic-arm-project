from itertools import combinations
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np

from src.control.white_sort.detector import config, check_neighbors
from src.control.white_sort.stack import Stack, separate_cubes, staggered_rows


def scene():
    # Board frame 173019. Use original boxes before stack labels override clearance.
    path = Path(__file__).parent / 'fixtures' / 'staggered-floor.jpg'
    image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
    items = [dict(bbox_px=box, xy_mm=xy, confidence=score, reachable=True)
             for box, xy, score in [
                 ([302,52,126,161], [17,285.5], .84),
                 ([86,51,137,165], [-41.7,289.4], .88),
                 ([196,214,158,189], [-7.8,228.4], .94),
                 ([409,212,146,182], [41,227.7], .92)]]
    check_neighbors(items, config())
    return image, dict(outline=[[1,1]], pose=dict(ok=True), detections=items)


def test_staggered_rows_and_remaining_subsets():
    im, data = scene()
    cfg = config()
    assert not separate_cubes(data, cfg)
    tracker = Stack()
    tracker.samples.extend([2,2,2])
    with patch('src.control.white_sort.stack.estimate', return_value=2):
        for n in (4,3,2):
            for group in combinations(data['detections'],n):
                info = tracker.observe(im, dict(data,detections=list(group)),cfg,1)
                assert info['layers'] == 1 and not info['blocked'] and not info['ready']
    assert not tracker.samples
    assert [obj['reachable'] for obj in data['detections']] == [True,True,False,False]


def test_do_not_override_ambiguous_geometry_or_missing_edges():
    im, data = scene()
    cfg = config()
    assert staggered_rows(im,data,cfg)
    assert not staggered_rows(im,dict(data,pose=dict(ok=False)),cfg)
    no_edge = im.copy()
    no_edge[98:152,333:397] = 160
    assert not staggered_rows(no_edge,data,cfg)
    items = data['detections']
    for change in [dict(confidence=.4), dict(bbox_px=[302,52,126,247]),
                   dict(xy_mm=[17,249]), dict(bbox_px=[210,52,126,161]),
                   dict(bbox_px=[302,5,126,190])]:
        assert not staggered_rows(im,dict(data,detections=[dict(items[0],**change)]+items[1:]),cfg)
    with patch('src.control.white_sort.stack.stack_anchor',return_value=(312,270,90,177)), \
         patch('src.control.white_sort.stack.staggered_rows') as override, \
         patch.object(Stack,'_observe',return_value={'layers':4,'ready':False}):
        assert Stack().observe(im,data,cfg,1)['layers'] == 4
        override.assert_not_called()
