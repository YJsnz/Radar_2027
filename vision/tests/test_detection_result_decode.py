import pytest
import torch

from detect_function import YOLOv5Detector
from utils.general import xyxy2xywh


def _legacy_decode(det, names):
    detections = []
    annotations = []
    for *xyxy, conf, cls in reversed(det):
        class_id = int(cls)
        annotations.append((class_id, tuple(float(value) for value in xyxy), float(conf)))
        xywh = xyxy2xywh(torch.tensor(xyxy).view(1, 4)).view(-1).tolist()
        xywh = [round(value) for value in xywh]
        xywh = [xywh[0] - xywh[2] // 2, xywh[1] - xywh[3] // 2, xywh[2], xywh[3]]
        detections.append((names[class_id], xywh, float(conf)))
    return detections, annotations


@pytest.mark.parametrize(
    "device",
    ["cpu"] + (["cuda"] if torch.cuda.is_available() else []),
)
def test_bulk_decode_matches_per_value_legacy_behavior(device):
    detector = YOLOv5Detector.__new__(YOLOv5Detector)
    detector.names = {0: "R1", 1: "B3"}
    det = torch.tensor(
        [
            [12.0, 19.0, 47.0, 63.0, 0.8125, 0.0],
            [100.0, 150.0, 127.0, 181.0, 0.9375, 1.0],
            [2.0, 4.0, 9.0, 12.0, 0.5, 0.0],
        ],
        dtype=torch.float32,
        device=device,
    )

    expected = _legacy_decode(det, detector.names)
    actual = detector._decode_detection_rows(det, include_annotations=True)

    assert actual == expected
