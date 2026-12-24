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


def test_dynamic_armor_cache_separates_weights_and_runtime(tmp_path):
    from armor_engine_cache import armor_cache_path

    weights = tmp_path / "models" / "armor.pt"
    weights.parent.mkdir()
    weights.write_bytes(b"first")
    cached = armor_cache_path(weights, "11.1", (8, 9))
    assert cached != armor_cache_path(weights, "11.0", (8, 9))
    assert cached != armor_cache_path(weights, "11.1", (8, 6))
    weights.write_bytes(b"second")
    assert cached != armor_cache_path(weights, "11.1", (8, 9))


def test_dynamic_batch_splits_without_reordering():
    from types import SimpleNamespace

    detector = YOLOv5Detector.__new__(YOLOv5Detector)
    detector.cuda_kernel_preprocessor = None
    detector.model = SimpleNamespace(engine=True, pt=False, jit=False, dynamic=True, batch_size=16)
    batches = []

    def predict_chunk(images):
        batches.append(len(images))
        return images

    detector.predict_batch = predict_chunk
    images = list(range(33))
    assert YOLOv5Detector.predict_batch(detector, images) == images
    assert batches == [16, 16, 1]
