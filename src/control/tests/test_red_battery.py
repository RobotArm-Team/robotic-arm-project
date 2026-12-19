import cv2
import numpy as np
from src.control.white_sort.stack import battery_templates, red_battery_top


def test_battery_requires_both_icons_and_rim_at_correct_layer():
    image = np.full((480,640,3), 160, np.uint8)
    for y, patch in zip((4,120),battery_templates()):
        image[y:y+88,236:356] = cv2.resize(patch,(120,88),interpolation=cv2.INTER_NEAREST)[:,:,None]
    profile = (3,310,219)
    assert red_battery_top(image,profile) is None
    image[4:96,210:215] = (20,30,130)
    assert red_battery_top(image,profile)['class_id'] == 'hazardous'
    assert red_battery_top(image,(4,310,219)) is None
    assert red_battery_top(image,(3,280,185)) is None
    image[120:208] = 160
    assert red_battery_top(image,profile) is None
