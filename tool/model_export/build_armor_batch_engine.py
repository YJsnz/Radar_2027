#!/usr/bin/env python3
"""Build the optional dynamic-batch armor TensorRT engine.

The generated profile is min=1, opt=8, max=16 at 320x320.  The current
``export.py`` derives opt as half of the requested maximum batch size.
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2] / "vision"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--weights", type=Path, default=PROJECT_ROOT / "models/armor.pt")
    destination = parser.add_mutually_exclusive_group()
    destination.add_argument("--output", type=Path, default=PROJECT_ROOT / "models/armor_batch.engine")
    destination.add_argument("--local-cache", action="store_true", help="写入视觉运行时的本机缓存")
    parser.add_argument("--device", default="0")
    parser.add_argument("--workspace", type=int, default=4)
    args = parser.parse_args()

    weights = args.weights.resolve()
    output = args.output.resolve()
    if not weights.is_file():
        parser.error(f"weights not found: {weights}")
    if args.local_cache:
        if weights != (PROJECT_ROOT / "models/armor.pt").resolve():
            parser.error("--local-cache 仅适用于项目默认 armor.pt")
        sys.path.insert(0, str(PROJECT_ROOT))
        import tensorrt as trt
        import torch
        from armor_engine_cache import armor_cache_path
        output = armor_cache_path(weights, trt.__version__, torch.cuda.get_device_capability(int(args.device)))
    output.parent.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="armor-batch-") as directory:
        temporary_weights = Path(directory) / "armor_batch.pt"
        shutil.copy2(weights, temporary_weights)
        command = [
            sys.executable,
            str(Path(__file__).resolve().with_name("export.py")),
            "--weights", str(temporary_weights),
            "--data", str(PROJECT_ROOT / "yaml/armor.yaml"),
            "--include", "engine",
            "--imgsz", "320", "320",
            "--batch-size", "16",
            "--dynamic",
            "--device", str(args.device),
            "--workspace", str(args.workspace),
        ]
        subprocess.run(command, cwd=PROJECT_ROOT, check=True)
        generated = temporary_weights.with_suffix(".engine")
        if not generated.is_file():
            raise RuntimeError("TensorRT export completed without producing an engine")
        shutil.move(str(generated), str(output))

    print(f"dynamic armor engine written to {output}")
    print("TensorRT profile: min=1, opt=8, max=16, input=3x320x320")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
