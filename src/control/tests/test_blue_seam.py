from unittest.mock import patch


def test_blue_gap_rejects_printed_line_and_neutral_shadow():
    from src.control.white_sort.stack import blue_gap
    frame = np.full((480,640,3), 110, np.uint8)
    frame[278:282,250:355] = 20
    assert blue_gap(frame,[277,283]) is None
    frame[278:282,250:355] = (46,21,12)
    assert blue_gap(frame,[277,306]) is None
    assert blue_gap(frame,[306,283,277]) == 283


def test_two_layer_rim_beats_short_printed_edge():
    from src.control.white_sort.stack import tall_profile
    image = np.full((480,640,3), 70, np.uint8)
    image[292:,:,0] = 95
    with patch('src.control.white_sort.stack.cv2.createLineSegmentDetector') as lsd:
        lsd.return_value.detect.return_value = (np.array([[236,301,360,289],
                                                         [265,319,320,312]]),)
        assert 294 < tall_profile(image,2,[])[1] < 296


def test_fourth_seam_preferred_over_battery_label():
    from src.control.white_sort.stack import upper_join
    gray = np.full((480,640),100,np.uint8)
    gray[99:110,210:380] = 24
    gray[138:155,245:334] = 15
    assert 102 <= upper_join(gray,311,219,138) <= 106


def test_cropped_three_requires_top_and_two_seams():
    from src.control.white_sort.stack import cropped_three
    image = np.full((480,640,3),70,np.uint8)
    image[276:,:,0] = 95
    gray = image[:,:,1].copy()
    gray[:80] = 170
    lines = np.array([[250,190,380,190],[260,276,380,276]])
    items = [dict(bbox_px=[220,0,190,180])]
    assert cropped_three(gray,image,lines,items)[0] == 3
    assert cropped_three(gray,image,lines[:1],items) is None
    gray[:80] = 70
    assert cropped_three(gray,image,lines,items) is None
import numpy as np


def test_four_projection_fixed_station_only():
    from src.control.white_sort.detector import config
    from src.control.white_sort.stack import four_projection
    from src.control.white_sort.geometry import Mat
    from src.control.white_sort.height_projection import check_height, seam_base
    cfg = config()
    mat = Mat(np.array([[36.4,26.3],[548.4,-7.2],[686,481.5],[-38.3,508.1]]), cfg)
    calibrated = four_projection(cfg)
    xy = seam_base(mat, [311,307], calibrated)
    assert check_height(mat, xy, calibrated, [307,219,105]) < 10
    assert check_height(mat, xy, calibrated, [307,219,139]) > 18
    assert 'stack_projection_focal_px' not in cfg
    assert 'stack_projection_focal_px' not in four_projection(dict(cfg,cube=30))
from src.control.white_sort.stack import blue_base_seam


def test_blue_seam_requires_both_sides_and_matching_height():
    image = np.full((480, 640, 3), 70, np.uint8)
    image[283:, 245:265, 0] = 95
    assert blue_base_seam(image, 195) is None
    image[275:, 330:350, 0] = 95
    assert 277 < blue_base_seam(image, 195) < 281
    assert blue_base_seam(image, 150) is None


def test_offset_pair_requires_aligned_lower_box():
    from src.control.white_sort.stack import tall_profile
    image = np.full((480, 640, 3), 70, np.uint8)
    image[283:, 267:287, 0] = 95
    image[275:, 352:372, 0] = 95
    upper = dict(class_id='other', confidence=.94, bbox_px=[234,73,167,213])
    lower = dict(class_id='recyclable', confidence=.52, bbox_px=[240,265,151,89])
    with patch('src.control.white_sort.stack.cv2.createLineSegmentDetector') as lsd:
        lsd.return_value.detect.return_value = (np.array([[10,20,30,40]]),)
        assert tall_profile(image, 2, [lower,upper]) == (2,278.5,None)
        lower['bbox_px'][0] += 60
        assert tall_profile(image, 2, [upper,lower]) is None
