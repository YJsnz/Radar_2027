"""Optional CV-CUDA preprocessing for fixed-shape YOLO TensorRT inputs."""

from __future__ import annotations

import numpy as np
import torch


class CVCudaPreprocessor:
    def __init__(self, device: torch.device):
        try:
            import cvcuda
        except ImportError as error:
            raise RuntimeError(
                "CV-CUDA 未安装；按 vision/requirements-acceleration.txt 安装，"
                "或将 inference.preprocess_backend 设为 opencv"
            ) from error

        if device.type != "cuda":
            raise RuntimeError("CV-CUDA 预处理需要 CUDA 设备")

        self.cvcuda = cvcuda
        self.device = device
        self.rgb_indices = torch.tensor((2, 1, 0), dtype=torch.long, device=device)

    @staticmethod
    def _letterbox_geometry(image_shape, target_shape, stride, auto):
        height, width = image_shape
        target_height, target_width = target_shape
        ratio = min(target_height / height, target_width / width)
        new_width, new_height = int(round(width * ratio)), int(round(height * ratio))
        pad_width, pad_height = target_width - new_width, target_height - new_height
        if auto:
            pad_width, pad_height = pad_width % stride, pad_height % stride
        pad_width /= 2
        pad_height /= 2
        left, right = int(round(pad_width - 0.1)), int(round(pad_width + 0.1))
        top, bottom = int(round(pad_height - 0.1)), int(round(pad_height + 0.1))
        return (new_height, new_width), (left, top, right, bottom)

    def _prepare_chw(self, image, target_shape, stride=32, auto=False):
        image_shape = tuple(int(value) for value in image.shape[-2:])
        resized_shape, padding = self._letterbox_geometry(
            image_shape, target_shape, int(stride), bool(auto)
        )
        if resized_shape != image_shape:
            image = self.cvcuda.tv.resize(
                image,
                resized_shape,
                interpolation="bilinear",
                antialias=False,
            )
        if any(padding):
            # Existing detector call passes model.stride as OpenCV's color;
            # OpenCV treats the scalar as BGR=(stride, 0, 0).
            image = self.cvcuda.tv.pad(image, padding, fill=(int(stride), 0, 0))
        image = self.cvcuda.tv.to_dtype(image, torch.float32, scale=True)
        image = image.index_select(0, self.rgb_indices).unsqueeze(0)
        return image

    def prepare_chw(self, image, target_shape, stride=32, auto=False):
        if image.ndim != 3 or image.shape[0] != 3 or image.dtype != torch.uint8:
            raise ValueError("CV-CUDA GPU ROI 画布必须是 CHW 三通道 uint8")
        return self._prepare_chw(image, target_shape, stride=stride, auto=auto)

    def prepare(self, image, target_shape, stride=32, auto=False):
        if image is None or image.ndim != 3 or image.shape[2] != 3:
            raise ValueError("CV-CUDA 输入必须是 HWC 三通道图像")
        if image.dtype != np.uint8:
            raise ValueError("CV-CUDA 输入必须是 uint8 图像")
        if not image.flags.c_contiguous:
            image = np.ascontiguousarray(image)

        gpu_hwc = torch.from_numpy(image).to(self.device)
        gpu_chw = gpu_hwc.permute(2, 0, 1).contiguous()
        return self._prepare_chw(gpu_chw, target_shape, stride=stride, auto=auto)

    def pack_rois(self, image, roi_positions, canvas_size, padding=10, include_display=False):
        """Crop and pack frame ROIs on GPU, preserving legacy canvas placement."""
        image_height, image_width = image.shape[:2]
        canvas_width, canvas_height = (int(canvas_size[0]), int(canvas_size[1]))
        plans = []
        current_rois = []
        x = y = row_height = 0

        for index, (left, top, width, height) in enumerate(roi_positions):
            left, top = int(left), int(top)
            right = min(image_width, max(0, left + int(width)))
            bottom = min(image_height, max(0, top + int(height)))
            left = min(image_width, max(0, left))
            top = min(image_height, max(0, top))
            width = max(0, right - left)
            height = max(0, bottom - top)
            padded_width, padded_height = width + 2 * padding, height + 2 * padding
            if padded_width > canvas_width or padded_height > canvas_height:
                continue
            if x + padded_width > canvas_width:
                x = 0
                y += row_height
                row_height = 0
            if y + padded_height > canvas_height:
                if current_rois:
                    plans.append(current_rois)
                current_rois = []
                x = y = row_height = 0

            current_rois.append(
                (index, x + padding, y + padding, width, height, x, y, left, top)
            )
            x += padded_width
            row_height = max(row_height, padded_height)

        if current_rois:
            plans.append(current_rois)

        gpu_hwc = torch.from_numpy(np.ascontiguousarray(image)).to(self.device)
        gpu_chw = gpu_hwc.permute(2, 0, 1).contiguous()
        packed = []
        for plan in plans:
            canvas = torch.zeros(
                (3, canvas_height, canvas_width), dtype=torch.uint8, device=self.device
            )
            display = (
                np.zeros((canvas_height, canvas_width, 3), dtype=np.uint8)
                if include_display
                else None
            )
            roi_records = []
            for index, rx, ry, width, height, ox, oy, left, top in plan:
                if width and height:
                    crop = self.cvcuda.tv.crop(gpu_chw, top, left, height, width)
                    canvas[:, ry:ry + height, rx:rx + width].copy_(crop)
                    if display is not None:
                        display[ry:ry + height, rx:rx + width] = image[
                            top:top + height, left:left + width
                        ]
                roi_records.append((index, rx, ry, width, height, ox, oy))
            packed.append((canvas, roi_records, display))
        return packed
