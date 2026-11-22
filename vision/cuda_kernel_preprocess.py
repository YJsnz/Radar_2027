"""Optional fused Triton kernel for packed ROI TensorRT preprocessing."""

from __future__ import annotations

import numpy as np
import torch

try:
    import triton
    import triton.language as tl
except ImportError:  # pragma: no cover - depends on the optional CUDA environment
    triton = None
    tl = None


if triton is not None:
    @triton.jit
    def _pack_resize_rgb_kernel(
        image,
        roi_data,
        output,
        image_width: tl.constexpr,
        canvas_height: tl.constexpr,
        canvas_width: tl.constexpr,
        output_height: tl.constexpr,
        output_width: tl.constexpr,
        resized_height: tl.constexpr,
        resized_width: tl.constexpr,
        pad_top: tl.constexpr,
        pad_left: tl.constexpr,
        fill_value: tl.constexpr,
        roi_count: tl.constexpr,
        BLOCK: tl.constexpr,
    ):
        pixel = tl.program_id(0) * BLOCK + tl.arange(0, BLOCK)
        channel = tl.program_id(1)
        x = pixel % output_width
        y = pixel // output_width
        valid = pixel < output_height * output_width
        in_resized = (
            valid
            & (x >= pad_left)
            & (x < pad_left + resized_width)
            & (y >= pad_top)
            & (y < pad_top + resized_height)
        )

        scale_x = resized_width / canvas_width
        scale_y = resized_height / canvas_height
        canvas_x = (x - pad_left + 0.5) / scale_x - 0.5
        canvas_y = (y - pad_top + 0.5) / scale_y - 0.5
        floor_x = tl.floor(canvas_x)
        floor_y = tl.floor(canvas_y)
        x0 = tl.maximum(0, tl.minimum(canvas_width - 1, floor_x.to(tl.int32)))
        x1 = tl.maximum(0, tl.minimum(canvas_width - 1, floor_x.to(tl.int32) + 1))
        y0 = tl.maximum(0, tl.minimum(canvas_height - 1, floor_y.to(tl.int32)))
        y1 = tl.maximum(0, tl.minimum(canvas_height - 1, floor_y.to(tl.int32) + 1))
        weight_x = canvas_x - floor_x
        weight_y = canvas_y - floor_y

        selected = tl.full((BLOCK,), -1, tl.int32)
        selected_left = tl.full((BLOCK,), 0, tl.int32)
        selected_top = tl.full((BLOCK,), 0, tl.int32)
        selected_width = tl.full((BLOCK,), 0, tl.int32)
        selected_height = tl.full((BLOCK,), 0, tl.int32)
        selected_x = tl.full((BLOCK,), 0, tl.int32)
        selected_y = tl.full((BLOCK,), 0, tl.int32)
        for roi_index in range(roi_count):
            source_left = tl.load(roi_data + roi_index * 6 + 0)
            source_top = tl.load(roi_data + roi_index * 6 + 1)
            roi_width = tl.load(roi_data + roi_index * 6 + 2)
            roi_height = tl.load(roi_data + roi_index * 6 + 3)
            roi_x = tl.load(roi_data + roi_index * 6 + 4)
            roi_y = tl.load(roi_data + roi_index * 6 + 5)
            overlaps_sample = (
                (x0 <= roi_x + roi_width - 1)
                & (x1 >= roi_x)
                & (y0 <= roi_y + roi_height - 1)
                & (y1 >= roi_y)
                & (roi_width > 0)
                & (roi_height > 0)
            )
            take_roi = (selected < 0) & overlaps_sample
            selected = tl.where(take_roi, roi_index, selected)
            selected_left = tl.where(take_roi, source_left, selected_left)
            selected_top = tl.where(take_roi, source_top, selected_top)
            selected_width = tl.where(take_roi, roi_width, selected_width)
            selected_height = tl.where(take_roi, roi_height, selected_height)
            selected_x = tl.where(take_roi, roi_x, selected_x)
            selected_y = tl.where(take_roi, roi_y, selected_y)

        channel_offset = 2 - channel
        sx0 = selected_left + x0 - selected_x
        sx1 = selected_left + x1 - selected_x
        sy0 = selected_top + y0 - selected_y
        sy1 = selected_top + y1 - selected_y
        roi_valid = selected >= 0
        x0_inside = (x0 >= selected_x) & (x0 < selected_x + selected_width)
        x1_inside = (x1 >= selected_x) & (x1 < selected_x + selected_width)
        y0_inside = (y0 >= selected_y) & (y0 < selected_y + selected_height)
        y1_inside = (y1 >= selected_y) & (y1 < selected_y + selected_height)
        c00_valid = roi_valid & x0_inside & y0_inside
        c10_valid = roi_valid & x1_inside & y0_inside
        c01_valid = roi_valid & x0_inside & y1_inside
        c11_valid = roi_valid & x1_inside & y1_inside

        value00 = tl.load(
            image + (sy0 * image_width + sx0) * 3 + channel_offset,
            mask=in_resized & c00_valid,
            other=0,
        ).to(tl.float32)
        value10 = tl.load(
            image + (sy0 * image_width + sx1) * 3 + channel_offset,
            mask=in_resized & c10_valid,
            other=0,
        ).to(tl.float32)
        value01 = tl.load(
            image + (sy1 * image_width + sx0) * 3 + channel_offset,
            mask=in_resized & c01_valid,
            other=0,
        ).to(tl.float32)
        value11 = tl.load(
            image + (sy1 * image_width + sx1) * 3 + channel_offset,
            mask=in_resized & c11_valid,
            other=0,
        ).to(tl.float32)

        interpolated = (
            value00 * (1.0 - weight_x) * (1.0 - weight_y)
            + value10 * weight_x * (1.0 - weight_y)
            + value01 * (1.0 - weight_x) * weight_y
            + value11 * weight_x * weight_y
        )
        # Match CV-CUDA's uint8 resize rounding before normalizing to float.
        quantized = tl.extra.cuda.libdevice.rint(interpolated)
        normalized = tl.where(in_resized, quantized / 255.0, 0.0)
        if channel == 2:
            normalized = tl.where(in_resized, normalized, fill_value / 255.0)
        output_offset = channel * output_height * output_width + pixel
        tl.store(output + output_offset, normalized, mask=valid)


class CudaKernelPreprocessor:
    """Pack image ROIs and preprocess them into TensorRT input tensors in one kernel."""

    def __init__(self, device: torch.device):
        if triton is None:
            raise RuntimeError(
                "自定义 CUDA 核函数需要 Triton；请安装与当前 CUDA 版 PyTorch 匹配的 Triton"
            )
        if device.type != "cuda":
            raise RuntimeError("自定义 CUDA 核函数预处理需要 CUDA 设备")
        self.device = device

    @staticmethod
    def _plan_rois(image_shape, roi_positions, canvas_size, padding):
        image_height, image_width = image_shape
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
        return plans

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
        left = int(round(pad_width - 0.1))
        right = int(round(pad_width + 0.1))
        top = int(round(pad_height - 0.1))
        bottom = int(round(pad_height + 0.1))
        return (new_height, new_width), (left, top, right, bottom)

    def pack_rois(self, image, roi_positions, canvas_size, target_shape, stride=32, auto=False,
                  padding=10, include_display=False, output_buffer=None):
        if image is None or image.ndim != 3 or image.shape[2] != 3 or image.dtype != np.uint8:
            raise ValueError("CUDA 核函数输入必须是 HWC 三通道 uint8 图像")
        if not image.flags.c_contiguous:
            image = np.ascontiguousarray(image)

        plans = self._plan_rois(image.shape[:2], roi_positions, canvas_size, padding)
        if not plans:
            return []

        gpu_image = torch.from_numpy(image).to(self.device)
        canvas_width, canvas_height = int(canvas_size[0]), int(canvas_size[1])
        (resized_height, resized_width), (pad_left, pad_top, _, _) = self._letterbox_geometry(
            (canvas_height, canvas_width), target_shape, int(stride), bool(auto)
        )
        output_height, output_width = (int(target_shape[0]), int(target_shape[1]))
        fill_value = int(stride)
        outputs = []

        for plan in plans:
            roi_rows = np.asarray(
                [(left, top, width, height, rx, ry)
                 for _, rx, ry, width, height, _, _, left, top in plan],
                dtype=np.int32,
            )
            gpu_rois = torch.as_tensor(roi_rows, device=self.device)
            if output_buffer is not None and len(plans) == 1:
                if tuple(output_buffer.shape) != (1, 3, output_height, output_width):
                    raise ValueError("CUDA Graph 输入缓冲区与融合预处理输出尺寸不一致")
                if output_buffer.dtype != torch.float32 or output_buffer.device != self.device:
                    raise ValueError("CUDA Graph 输入缓冲区必须是 CUDA float32 张量")
                output = output_buffer
            else:
                output = torch.empty(
                    (1, 3, output_height, output_width), dtype=torch.float32, device=self.device
                )
            _pack_resize_rgb_kernel[(triton.cdiv(output_height * output_width, 256), 3)](
                gpu_image,
                gpu_rois,
                output,
                image.shape[1],
                canvas_height,
                canvas_width,
                output_height,
                output_width,
                resized_height,
                resized_width,
                pad_top,
                pad_left,
                fill_value,
                len(plan),
                256,
            )
            display = None
            if include_display:
                display = np.zeros((canvas_height, canvas_width, 3), dtype=np.uint8)
                for _, rx, ry, width, height, _, _, left, top in plan:
                    if width and height:
                        display[ry:ry + height, rx:rx + width] = image[
                            top:top + height, left:left + width
                        ]
            roi_records = [
                (index, rx, ry, width, height, ox, oy)
                for index, rx, ry, width, height, ox, oy, _, _ in plan
            ]
            outputs.append((output, roi_records, display))
        return outputs
