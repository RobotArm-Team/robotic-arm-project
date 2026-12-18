"""Offline regression checks. No board, camera or servo access."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import cv2
import numpy as np

from src.control.white_sort import Workspace, same_target, representative_target
from src.control.white_sort.detector import Detector, config
from src.control.white_sort.geometry import Mat, rectify, find_mat
from src.control.white_sort.kinematics import plan


class WhiteSortTests(unittest.TestCase):
    def test_blue_contact(self):
        cfg = config()
        self.assertNotIn('contact_trial', cfg)
        cfg['contact_trial'] = dict(class_id='recyclable', xy=[58.1,318.6], radius=2.5,
                                    pick=[76,8,63,79,90], above=[76,24,49,81,90], min_z=8)
        for point in [(58.1,318.2),(58,319),(58.2,318.6)]:
            self.assertEqual(plan(*point,cfg,'recyclable')['pick'], [76,8,63,79,90])
            self.assertEqual(plan(*point,cfg,'other'), plan(*point,cfg))
        for point in [(62.7,317.7),(-63,311),(64,322)]:
            self.assertEqual(plan(*point,cfg,'recyclable'), plan(*point,cfg))
        cfg['contact_trial']['min_z'] = 10
        self.assertIsNone(plan(58.1,318.6,cfg,'recyclable'))

    def setUp(self):
        self.cfg = config()

    def test_left_corner_teaching(self):
        for point in [(-64.7,201.4), (-66,199.7), (-65,201.9)]:
            self.assertEqual(plan(*point, self.cfg)['pick'], [103,59,22,39,90])
        baseline = dict(self.cfg, local_teaching=[])
        for x, y in [(0, 201), (64, 201), (-65, 265)]:
            self.assertEqual(plan(x, y, self.cfg), plan(x, y, baseline))

    def test_clipped_retry(self):
        det = Detector.__new__(Detector)
        frame = np.full((480,640,3), 220, np.uint8)
        frame[430:,:90] = [75,25,10]
        det.predict = Mock(side_effect=[[], [('recyclable', .71, [522,286,118,187])]])
        self.assertEqual(det.edge_predictions(frame), [('recyclable',.71,[0,314,90,166])])
        det.predict = Mock(side_effect=[[], [('other', .8, [522,286,118,187])]])
        self.assertEqual(det.edge_predictions(frame), [])
        original = [('kitchen',.78,[0,299,104,180])]
        det.predict = Mock(side_effect=[original, [('recyclable',.69,[1,274,146,197])]])
        self.assertEqual(det.edge_predictions(frame), [('recyclable',.69,original[0][2])])
        det.predict = Mock(side_effect=[original, []])
        self.assertLess(det.edge_predictions(frame)[0][1], .55)

    def test_border_echo_requires_empty_tail(self):
        frame = np.full((480,640,3), 200, np.uint8)
        item = ('kitchen',.52,[0,26,41,303])
        items = [item, ('hazardous',.75,[0,1,137,177])]
        self.assertTrue(Detector.border_echo(frame,item,items))
        self.assertFalse(Detector.border_echo(frame,item,[item]))
        frame[220:260,:35] = [30,130,20]
        self.assertFalse(Detector.border_echo(frame,item,items))

    def test_taught_points(self):
        for radius, sample in self.cfg['samples']:
            path = plan(0, radius, self.cfg)
            self.assertEqual(path['pick'][:4], sample[:4])
            self.assertNotEqual(path['pick'], path['above'])

    def test_limits(self):
        for x in [-79, 0, 79]:
            for y in [186, 200.5, 265, 295]:
                self.assertTrue(plan(x, y, self.cfg))
            self.assertIsNone(plan(x, 344, self.cfg))
        for x,y in [(79.1,265),(-79.1,265),(0,185.9),(0,329.5)]:
            self.assertIsNone(plan(x, y, self.cfg))

    def test_projection(self):
        mat = Mat(rectify(self.cfg['corners']), self.cfg)
        points = [[0,0], [79,79], [-79,-79], [-64.5, -64.5]]
        np.testing.assert_allclose(mat.world(mat.pixels(points)), points, atol=.05)
        with self.assertRaises(ValueError):
            find_mat(np.zeros((480,640,3), dtype=np.uint8), self.cfg)

    def test_return_view(self):
        def render(corners):
            frame = np.full((480, 640, 3), 240, np.uint8)
            outline = Mat(rectify(corners), self.cfg).outline()
            cv2.polylines(frame, [np.int32(outline)], True, (15, 15, 15), 3)
            return frame

        frame = render([[45,18], [528,-7], [645,440], [-19,475]])
        mat = find_mat(frame, self.cfg)
        np.testing.assert_allclose(mat.world([[296,192]]), [[0,0]], atol=1)
        frame[:70] = 240
        with self.assertRaises(ValueError):
            find_mat(frame, self.cfg)
        with self.assertRaises(ValueError):
            find_mat(render([[115,38], [496,16], [602,437], [42,462]]), self.cfg)

    def test_clipped_corner(self):
        corners = [[69,39], [544,16], [652,459], [1,474]]
        mat = Mat(rectify(corners), self.cfg)
        np.testing.assert_allclose(mat.locate([0,298,114,182]), [-64.5,-64.5], atol=2)

    def test_upper_right(self):
        mat = Mat(rectify([[45,18], [528,-7], [645,440], [-19,475]]), self.cfg)
        frame = np.full((480,640,3), 180, np.uint8)
        boxes = [[425,0,140,h] for h in (78, 99)]
        for box in boxes:
            raw = mat.locate(box)
            np.testing.assert_equal(mat.refine_upper_right(frame, box, raw), raw)
        frame[73:76,450:540] = 30
        estimates = [mat.refine_upper_right(frame, b, mat.locate(b)) for b in boxes]
        self.assertAlmostEqual(estimates[0][1], estimates[1][1])
        for xy in [(62.3, 317.4), (62.1, 318.1), (62.7, 317.7), (64.4, 318.9)]:
            self.assertEqual(plan(*xy, self.cfg),
                             dict(pick=[76, 4, 61, 92, 90], above=[76, 20, 46, 95, 90]))
        self.assertIsNone(plan(64, 322, self.cfg))
        previous = dict(self.cfg, local_teaching=[p for p in self.cfg['local_teaching']
                                                  if p['xy'][0] < 0])
        for xy in [(-63.2, 311.8), (-64.7, 201.4), (62.3, 205)]:
            self.assertEqual(plan(*xy, self.cfg), plan(*xy, previous))

    def test_upper_left(self):
        mat = Mat(rectify([[34,35],[515,3],[640,440],[-29,475]]), self.cfg)
        im = np.full((480,640,3), 200, np.uint8)
        im[:95,26:115] = [5,10,65]
        im[95:101,26:115] = [6,10,35]
        im[101:130,26:115] = [55,55,55]
        for h in [165,172,176]:
            box = [0,0,140,h]
            corrected = mat.refine_upper_contact(im, box, mat.locate(box))
            self.assertAlmostEqual(corrected[0], mat.world([[70,98]])[0,0], delta=.5)
        self.assertEqual(plan(-63.4,311.3,self.cfg)['pick'], [100,4,63,90,90])
        path = plan(-59, 311.8, self.cfg)
        self.assertEqual(path['pick'], [99, 4, 59, 96, 90])
        for xy in [(-63.5, 312.3), (-60.3, 314.5)]:
            path = plan(*xy, self.cfg)
            for pose in path.values():
                self.assertTrue(all(4 <= angle <= 176 for angle in pose))
        self.assertIsNone(plan(-64.1, 316.4, self.cfg))
        self.assertTrue(plan(-60.6, 313.8, self.cfg))
        self.assertIsNone(plan(-60, 341, self.cfg))

    def test_short_edge_needs_cross(self):
        mat = Mat(rectify(self.cfg['corners']), self.cfg)
        frame = np.full((480,640,3), 240, np.uint8)
        cv2.polylines(frame, [np.int32(mat.outline())], True, (15,15,15), 3)
        frame[:80, 220:] = 240
        with self.assertRaises(ValueError):
            find_mat(frame, self.cfg)
        center = tuple(np.rint(mat.pixels([[0,0]])[0]).astype(int))
        cv2.drawMarker(frame, center, (10,10,10), cv2.MARKER_CROSS, 100, 4)
        find_mat(frame, self.cfg)

    def test_reject_switching_objects(self):
        samples = [dict(xy_mm=[-60,y]) for y in (313.7,313.9,316.4)]
        self.assertIs(representative_target(samples), samples[1])
        item = dict(class_id='recyclable', xy_mm=[0,265], reachable=True)
        self.assertTrue(same_target(item,dict(item,xy_mm=[1,266])))
        for changed in [dict(reachable=False),dict(class_id='other'),dict(xy_mm=[10,265])]:
            self.assertFalse(same_target(item, dict(item,**changed)))

    def test_interlock_precedes_writes(self):
        ctrl = Mock(_stop=threading.Event())
        agent = SimpleNamespace(GCONTROL=SimpleNamespace(enabled=True), DRY_RUN=False)
        ws = Workspace(agent)
        with self.assertRaises(ValueError):
            ws.move(ctrl, self.cfg['observe'])
        agent.GCONTROL.enabled = False
        with self.assertRaises(ValueError):
            ws.move(ctrl, [85,127,2,-1,90])
        ctrl._move.assert_not_called()
        ctrl._ensure_arm.assert_not_called()


if __name__ == '__main__':
    unittest.main()
