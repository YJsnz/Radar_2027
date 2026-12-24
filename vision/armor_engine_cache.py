"""动态装甲板引擎由本机的 TensorRT、GPU 架构与原始权重共同决定。"""
import hashlib
from pathlib import Path


def armor_cache_path(weights, trt_version, capability):
    weights = Path(weights)
    major, minor = capability
    fingerprint = hashlib.sha256(weights.read_bytes()).hexdigest()[:16]
    return (weights.parent.parent / '.cache' / 'tensorrt' / trt_version
            / f'sm{major}{minor}' / f'armor_batch-{fingerprint}.engine')
