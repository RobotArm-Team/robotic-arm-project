"""Offline regression checks. No board, camera or servo access."""
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import numpy as np

from src.control.white_sort import Workspace, same_target
from src.control.white_sort.detector import config
from src.control.white_sort.geometry import Mat, rectify, find_mat
from src.control.white_sort.kinematics import plan


class WhiteSortTests(unittest.TestCase):
    def setUp(self):
        self.cfg = config()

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

    def test_clipped_corner(self):
        corners = [[69,39], [544,16], [652,459], [1,474]]
        mat = Mat(rectify(corners), self.cfg)
        np.testing.assert_allclose(mat.locate([0,298,114,182]), [-64.5,-64.5], atol=2)

    def test_reject_switching_objects(self):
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
