"""Export the locally trained YOLO detector for the board CPU (onnx, onnxruntime)."""
from pathlib import Path
import argparse

import numpy as np
import onnxruntime as ort
import torch
from ultralytics import YOLO


def export(source, output):
    net = YOLO(str(source))
    labels = Path(__file__).with_name('classes.txt').read_text(encoding='utf-8').splitlines()
    if [net.names[i] for i in range(len(net.names))] != labels:
        raise ValueError('Class order does not match classes.txt')
    model = net.model.float().eval().fuse()
    head = model.model[-1]
    head.export, head.format, head.dynamic = True, 'onnx', False
    x = torch.zeros(1, 3, 416, 416)
    with torch.no_grad():
        expected = model(x)
        if tuple(expected.shape) != (1, 8, 3549):
            raise ValueError('Unexpected prediction shape')
        torch.onnx.export(model, x, str(output), input_names=['images'],
                          output_names=['pred'], opset_version=15, dynamo=False)
    session = ort.InferenceSession(str(output), providers=['CPUExecutionProvider'])
    actual = session.run(['pred'], {'images': x.numpy()})[0]
    np.testing.assert_allclose(actual, expected.numpy(), rtol=.001, atol=.001)
    print('Verified', output)


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('output', type=Path, help='Path for block-full-v3-map32-best.onnx')
    args = parser.parse_args()
    if args.output.suffix.lower() != '.onnx':
        parser.error('Expected an .onnx file')
    export(Path(__file__).resolve().parents[2]/'models'/'block-full-v3-map32-best.pt', args.output)
