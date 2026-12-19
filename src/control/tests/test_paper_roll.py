import cv2
import numpy as np
from src.control.white_sort.detector import paper_template, paper_evidence


def test_paper_requires_both_icon_and_yellow_band():
    image = np.full((480, 640, 3), 210, np.uint8)
    image[160:252, 236:356] = cv2.resize(paper_template(), (120, 92))[:, :, None]
    assert paper_evidence(image)[2] is None
    image[256:262, 236:356] = (0, 180, 220)
    seam, score, box = paper_evidence(image)
    assert seam and score >= .78 and box
    image[160:252, 236:356] = 210
    assert paper_evidence(image)[2] is None
