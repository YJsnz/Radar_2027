# 导入需要的库
import os
import sys
import platform
import hashlib
import tempfile
import time
from pathlib import Path, PurePosixPath, WindowsPath

# Windows下将PosixPath映射到WindowsPath，解决Linux保存的.pt模型在Windows加载报错的问题
import pathlib
if platform.system() == 'Windows':
    pathlib.PosixPath = pathlib.WindowsPath

# 初始化目录
import cv2

FILE = Path(__file__).resolve()
ROOT = FILE.parents[0]  # 定义YOLOv5的根目录
if str(ROOT) not in sys.path:
    sys.path.append(str(ROOT))  # 将YOLOv5的根目录添加到环境变量中（程序结束后删除）
ROOT = Path(os.path.relpath(ROOT, Path.cwd()))  # relative

from utils.general import (LOGGER, check_img_size, scale_boxes)

# 导入letterbox

import random
import torch
import numpy as np
from utils.general import non_max_suppression, xyxy2xywh
from utils.torch_utils import select_device
from utils.plots import Annotator
from models.common import DetectMultiBackend, get_tensorrt_logger
from utils.augmentations import letterbox
from armor_engine_cache import armor_cache_path
from cvcuda_preprocess import CVCudaPreprocessor
from cuda_kernel_preprocess import CudaKernelPreprocessor


def _resolve_tensorrt_engine(weights_path, device):
    """优先加载本机动态装甲板缓存，静态引擎仍从同名 ONNX 重建。"""
    engine_path = Path(weights_path).expanduser()
    if engine_path.suffix.lower() != '.engine' or not engine_path.is_file():
        return weights_path

    try:
        import tensorrt as trt
    except ImportError:
        return weights_path

    logger = get_tensorrt_logger(trt)

    def can_load(path):
        if not path.is_file():
            return False
        try:
            with trt.Runtime(logger) as runtime:
                return runtime.deserialize_cuda_engine(path.read_bytes()) is not None
        except Exception:
            return False

    if engine_path.resolve() == FILE.parent / 'models/armor_batch.engine':
        weights = engine_path.with_name('armor.pt')
        if weights.is_file():
            cached = armor_cache_path(weights.resolve(), trt.__version__, torch.cuda.get_device_capability(device))
            if can_load(cached):
                LOGGER.info(f"使用本机动态装甲板引擎: {cached}")
                return str(cached)

    if can_load(engine_path):
        return str(engine_path)

    onnx_path = engine_path.with_suffix('.onnx')
    if not onnx_path.is_file():
        return str(engine_path)

    major, minor = torch.cuda.get_device_capability(device)
    cache_dir = FILE.parent / '.cache' / 'tensorrt' / trt.__version__ / f'sm{major}{minor}'
    model_fingerprint = hashlib.sha256(onnx_path.read_bytes()).hexdigest()[:16]
    cache_path = cache_dir / f'{engine_path.stem}-{model_fingerprint}.engine'
    if can_load(cache_path):
        LOGGER.info(f"使用当前 TensorRT/GPU 缓存引擎: {cache_path}")
        return str(cache_path)

    LOGGER.warning(
        f"{engine_path} 无法被当前 TensorRT {trt.__version__} 加载，"
        f"将从 {onnx_path.name} 重建本机引擎。"
    )
    builder = trt.Builder(logger)
    network_flags = 0
    if hasattr(trt.NetworkDefinitionCreationFlag, 'EXPLICIT_BATCH'):
        network_flags = 1 << int(trt.NetworkDefinitionCreationFlag.EXPLICIT_BATCH)
    network = builder.create_network(network_flags)
    parser = trt.OnnxParser(network, logger)
    if not parser.parse_from_file(str(onnx_path)):
        errors = '; '.join(str(parser.get_error(i)) for i in range(parser.num_errors))
        raise RuntimeError(f"TensorRT 无法解析 ONNX 模型 {onnx_path}: {errors}")

    if any(-1 in tuple(network.get_input(i).shape) for i in range(network.num_inputs)):
        raise RuntimeError(f"{onnx_path} 含动态输入，不能自动重建静态 TensorRT 引擎")

    config = builder.create_builder_config()
    config.set_memory_pool_limit(trt.MemoryPoolType.WORKSPACE, 4 << 30)
    if getattr(builder, 'platform_has_fast_fp16', False):
        config.set_flag(trt.BuilderFlag.FP16)
    serialized_engine = builder.build_serialized_network(network, config)
    if serialized_engine is None:
        raise RuntimeError(f"TensorRT 重建引擎失败: {onnx_path}")

    cache_dir.mkdir(parents=True, exist_ok=True)
    temporary_path = None
    try:
        with tempfile.NamedTemporaryFile(dir=cache_dir, suffix='.engine.tmp', delete=False) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(serialized_engine)
        os.replace(temporary_path, cache_path)
    finally:
        if temporary_path and temporary_path.exists():
            temporary_path.unlink()

    if not can_load(cache_path):
        cache_path.unlink(missing_ok=True)
        raise RuntimeError(f"TensorRT 重建的本机引擎无法加载: {cache_path}")
    LOGGER.info(f"本机 TensorRT 引擎已就绪: {cache_path}")
    return str(cache_path)


class YOLOv5Detector:
    def __init__(self, weights_path, img_size=(640, 640), conf_thres=0.70, iou_thres=0.2, max_det=10,
                 device='', classes=None, agnostic_nms=False, augment=False, visualize=False, half=True, dnn=False,
                 data='data/coco128.yaml', ui=False, cuda_graph=False, preprocess_backend='opencv'):
        # 设置设备：TensorRT 与比赛主程序显式请求 GPU 时不得静默切到 CPU。
        self.ui = ui
        requested_device = str(device).strip().lower() if device is not None else ''
        engine_model = str(weights_path).lower().endswith('.engine')
        if requested_device in ('', 'none'):
            if engine_model:
                requested_device = '0'
            elif torch.cuda.is_available():
                requested_device = '0'
            else:
                # 非 TensorRT 模型仍可在未指定设备时使用 CPU。
                requested_device = 'cpu'

        # YOLOv5 的 select_device 使用 CUDA_VISIBLE_DEVICES 编号。
        if requested_device.startswith('cuda'):
            if ':' in requested_device:
                requested_device = requested_device.split(':', 1)[1] or '0'
            else:
                requested_device = '0'
        elif requested_device == 'gpu':
            requested_device = '0'

        if requested_device != 'cpu':
            # 上层明确选 GPU 时，清除桌面/conda 启动环境里可能遗留的 -1 或
            # 其他设备掩码；必须在第一次 CUDA 可用性检查前设置。
            os.environ['CUDA_VISIBLE_DEVICES'] = requested_device
            if not torch.cuda.is_available():
                cuda_runtime = getattr(torch.version, 'cuda', None) or '未启用 CUDA 的 PyTorch'
                visible_devices = os.environ.get('CUDA_VISIBLE_DEVICES', '<unset>')
                raise RuntimeError(
                    f'已请求使用 GPU {requested_device}，但当前 Python 进程无法访问 CUDA '
                    f'(PyTorch={torch.__version__}, CUDA runtime={cuda_runtime}, '
                    f'CUDA_VISIBLE_DEVICES={visible_devices})。请检查 NVIDIA 驱动、GPU 设备权限，'
                    '并确保启动器使用 CUDA 版 PyTorch。'
                )

        self.device = select_device(requested_device)
        print(f"使用设备: {self.device} (requested={device})")

        # 加载模型 - 比赛显式使用 GPU；CPU模式仅供未指定设备的非 engine 模型回退。
        if engine_model:
            weights_path = _resolve_tensorrt_engine(weights_path, self.device)
        self.model = DetectMultiBackend(weights_path, device=self.device, dnn=dnn, fp16=False, data=data)

        stride, self.names, pt, jit, onnx, engine = self.model.stride, self.model.names, self.model.pt, self.model.jit, self.model.onnx, self.model.engine
        self.img_size = check_img_size(img_size, s=stride)
        self.preprocessing_backend = str(preprocess_backend).strip().lower()
        if self.preprocessing_backend not in ('opencv', 'cvcuda', 'cuda_kernel'):
            raise ValueError("preprocess_backend 仅支持 opencv、cvcuda 或 cuda_kernel")
        self.cvcuda_preprocessor = (
            CVCudaPreprocessor(self.device)
            if self.preprocessing_backend == 'cvcuda'
            else None
        )
        self.cuda_kernel_preprocessor = (
            CudaKernelPreprocessor(self.device)
            if self.preprocessing_backend == 'cuda_kernel'
            else None
        )
        self._gpu_rgb_channel_indices = (
            torch.tensor((2, 1, 0), dtype=torch.long, device=self.device)
            if engine and self.device.type == 'cuda'
            else None
        )
        self.colors = [[random.randint(0, 255) for _ in range(3)] for _ in self.names]
        self.half = False  # 当前模型配置使用全精度
        if pt or jit:
            self.model.model.float()
        self.save_time = 0
        self.conf_thres = conf_thres
        self.iou_thres = iou_thres
        self.max_det = max_det
        self.classes = classes
        self.agnostic_nms = agnostic_nms
        self.augment = augment
        self.visualize = visualize
        bs = 1
        self.model.warmup(imgsz=(1 if pt or self.model.triton else bs, 3, *self.img_size))
        self._cuda_graph = None
        self._cuda_graph_input = None
        self._cuda_graph_outputs = None
        self._cuda_graph_stream = None
        if cuda_graph:
            self._initialize_cuda_graph()

    @property
    def supports_dynamic_batch(self):
        """Return whether this backend accepts a runtime batch larger than one."""
        if self.model.pt or self.model.jit:
            return True
        if self.model.engine:
            return bool(getattr(self.model, 'dynamic', False))
        if self.model.onnx and hasattr(self.model, 'session'):
            batch_dimension = self.model.session.get_inputs()[0].shape[0]
            return isinstance(batch_dimension, str) or batch_dimension in (None, -1)
        return False

    @property
    def supports_cuda_graph(self):
        return bool(
            self.model.engine
            and not self.model.dynamic
            and self.model.trt_stream is not None
            and hasattr(self.model, 'forward_cuda_graph')
        )

    def _initialize_cuda_graph(self):
        if not self.supports_cuda_graph:
            print("CUDA Graph 不适用于当前后端或动态 TensorRT 引擎，回退普通推理")
            return

        try:
            self._cuda_graph_input = torch.empty_like(self.model.bindings['images'].data)
            self._cuda_graph_stream = torch.cuda.Stream(device=self.device)
            with torch.cuda.stream(self._cuda_graph_stream):
                self.model.forward_cuda_graph(self._cuda_graph_input)
            self._cuda_graph_stream.synchronize()

            self._cuda_graph = torch.cuda.CUDAGraph()
            with torch.cuda.graph(self._cuda_graph, stream=self._cuda_graph_stream):
                self._cuda_graph_outputs = self.model.forward_cuda_graph(self._cuda_graph_input)
            self._cuda_graph_stream.synchronize()
            print(f"TensorRT CUDA Graph 已捕获: {self.img_size[1]}x{self.img_size[0]}")
        except Exception as error:
            self._cuda_graph = None
            self._cuda_graph_input = None
            self._cuda_graph_outputs = None
            self._cuda_graph_stream = None
            print(f"TensorRT CUDA Graph 捕获失败，回退普通推理: {error}")

    def _run_model(self, im):
        if self._cuda_graph is None:
            return self.model(im, augment=self.augment, visualize=self.visualize)

        current_stream = torch.cuda.current_stream(self.device)
        self._cuda_graph_stream.wait_stream(current_stream)
        with torch.cuda.stream(self._cuda_graph_stream):
            if self._cuda_graph_input.data_ptr() != im.data_ptr():
                self._cuda_graph_input.copy_(im)
            self._cuda_graph.replay()
        current_stream.wait_stream(self._cuda_graph_stream)
        return self._cuda_graph_outputs

    def predict(self, img, annotate=True):
        # 对图片进行处理

        im0_shape = img.shape
        if self.cvcuda_preprocessor is not None:
            im = self.cvcuda_preprocessor.prepare(
                img,
                self.img_size,
                stride=self.model.stride,
                auto=self.model.pt,
            )
        else:
            can_prepare_on_gpu = (
                self._gpu_rgb_channel_indices is not None
                and img.ndim == 3
                and img.shape[2] == 3
                and img.dtype == np.uint8
                and img.flags.c_contiguous
            )
            if can_prepare_on_gpu:
                # Keep OpenCV's exact resize/padding behavior when needed, but defer
                # the BGR-to-RGB and HWC-to-CHW copy until after the CUDA upload.
                # Same-size ROI canvases skip letterbox because it is an identity.
                bgr = (
                    img
                    if tuple(img.shape[:2]) == tuple(self.img_size)
                    else letterbox(img, self.img_size, self.model.stride, auto=self.model.pt)[0]
                )
                im = torch.from_numpy(bgr).to(self.device)
                im = im.permute(2, 0, 1).index_select(0, self._gpu_rgb_channel_indices)
                im = im.unsqueeze(0).float()
                im /= 255
            else:
                im = letterbox(img, self.img_size, self.model.stride, auto=self.model.pt)[0]
                # cv2.imshow('im', im)
                im = im.transpose((2, 0, 1))[::-1]  # HWC to CHW, BGR to RGB
                im = np.ascontiguousarray(im)

                im = torch.from_numpy(im).to(self.device)
                im = im.float()
                im /= 255
                if len(im.shape) == 3:
                    im = im[None]  # expand for batch dim

        return self._predict_tensor(im, im0_shape, image=img, annotate=annotate)

    def predict_packed_rois(self, image, roi_positions, canvas_size, padding=10, include_display=False):
        """Run legacy armor canvases with the selected fused GPU ROI path."""
        if self.cvcuda_preprocessor is None and self.cuda_kernel_preprocessor is None:
            raise RuntimeError("predict_packed_rois 需要 cvcuda 或 cuda_kernel 预处理")

        canvas_height, canvas_width = int(canvas_size[1]), int(canvas_size[0])
        if self.cvcuda_preprocessor is not None:
            packed = self.cvcuda_preprocessor.pack_rois(
                image,
                roi_positions,
                canvas_size,
                padding=padding,
                include_display=include_display,
            )
            outputs = []
            for canvas, rois, display in packed:
                im = self.cvcuda_preprocessor.prepare_chw(
                    canvas,
                    self.img_size,
                    stride=self.model.stride,
                    auto=self.model.pt,
                )
                detections = self._predict_tensor(
                    im,
                    (canvas_height, canvas_width, 3),
                    image=None,
                    annotate=False,
                )
                if display is not None:
                    self.draw_detections(display, detections)
                outputs.append((detections, rois, display))
            return outputs

        output_buffer = (
            self._cuda_graph_input
            if self._cuda_graph is not None and self._cuda_graph_input.dtype == torch.float32
            else None
        )
        packed = self.cuda_kernel_preprocessor.pack_rois(
            image,
            roi_positions,
            canvas_size,
            self.img_size,
            stride=self.model.stride,
            auto=self.model.pt,
            padding=padding,
            include_display=include_display,
            output_buffer=output_buffer,
        )
        outputs = []
        for im, rois, display in packed:
            detections = self._predict_tensor(
                im,
                (canvas_height, canvas_width, 3),
                image=None,
                annotate=False,
            )
            if display is not None:
                self.draw_detections(display, detections)
            outputs.append((detections, rois, display))
        return outputs

    def _predict_tensor(self, im, im0_shape, image=None, annotate=True):
        pred = self._run_model(im)

        # NMS
        pred = non_max_suppression(pred, self.conf_thres, self.iou_thres, self.classes, self.agnostic_nms,
                                   max_det=self.max_det)

        # 用于存放结果
        detections = []
        self._pending_annotations = []

        # 处理预测结果
        for i, det in enumerate(pred):
            # gn = torch.tensor(im0.shape)[[1, 0, 1, 0]]  # normalization gain whwh
            if len(det):

                det[:, :4] = scale_boxes(im.shape[2:], det[:, :4], im0_shape).round()
                decoded, annotations = self._decode_detection_rows(det, include_annotations=self.ui)
                detections.extend(decoded)
                self._pending_annotations.extend(annotations)
                if self.ui and annotate and image is not None:
                    annotator = Annotator(np.ascontiguousarray(image), line_width=3, example=str(self.names))
                    for class_id, xyxy, conf in annotations:
                        label = f'{self.names[class_id]} {conf:.2f}'
                        annotator.box_label(xyxy, label, color=self.colors[class_id])
        # if self.save_data:
        #     if time.time() - self.save_time >= 1:
        #         self.save_time = time.time()
        #         save_path = "save_data/img/" + str(round(time.time())) + ".jpg"
        #         cv2.imwrite(save_path, img)
        #         # save_path = "save_data/img_ui/img_ui_" + str(round(time.time())) + ".jpg"
        #         # cv2.imwrite(save_path, im0)
                # print(1)

        # LOGGER.info(f'({t3 - t2:.3f}s)')

        return detections

    def _decode_detection_rows(self, det, include_annotations=False):
        """Copy all NMS rows to host once, then format detections on CPU."""
        detections = []
        annotations = []
        for row in reversed(det.detach().cpu().tolist()):
            xyxy = row[:4]
            conf = row[4]
            class_id = int(row[5])
            if include_annotations:
                annotations.append((class_id, tuple(xyxy), conf))

            xywh = xyxy2xywh(torch.tensor(xyxy).view(1, 4)).view(-1).tolist()
            xywh = [round(value) for value in xywh]
            xywh = [xywh[0] - xywh[2] // 2, xywh[1] - xywh[3] // 2, xywh[2], xywh[3]]
            detections.append((self.names[class_id], xywh, float(conf)))
        return detections, annotations

    def draw_detections(self, img, detections):
        """Draw returned detections after callers have copied any source ROIs."""
        if not self.ui or not detections:
            return

        annotator = Annotator(np.ascontiguousarray(img), line_width=3, example=str(self.names))
        for class_id, xyxy, conf in self._pending_annotations:
            cls = self.names[class_id]
            annotator.box_label(
                xyxy,
                f'{cls} {conf:.2f}',
                color=self.colors[class_id],
            )

    def predict_batch(self, images):
        """Run one model call for a list of equally sized logical images.

        Results use the same ``(class_name, xywh, confidence)`` format as
        :meth:`predict`, grouped by input image. Dynamic TensorRT, PyTorch and
        dynamic ONNX backends are supported. Static TensorRT callers should use
        the normalized-tile fallback instead.
        """
        if self.cuda_kernel_preprocessor is not None:
            raise RuntimeError("cuda_kernel 当前只支持 legacy 装甲板 ROI 拼接路径")
        images = list(images)
        if not images:
            return []
        # 超过 TensorRT profile 上限时分批，保持返回顺序与车辆 ROI 一致。
        if self.model.engine and self.supports_dynamic_batch:
            limit = self.model.batch_size
            if len(images) > limit:
                return [result for start in range(0, len(images), limit)
                        for result in self.predict_batch(images[start:start + limit])]
        if len(images) > 1 and not self.supports_dynamic_batch:
            raise RuntimeError('当前装甲模型后端不支持动态 batch')

        prepared = []
        originals = []
        for image in images:
            if image is None or image.size == 0:
                raise ValueError('batch 中存在空图像')
            original = np.ascontiguousarray(image)
            if self.cvcuda_preprocessor is not None:
                tensor_image = self.cvcuda_preprocessor.prepare(
                    original,
                    self.img_size,
                    stride=self.model.stride,
                    auto=False,
                )
                prepared.append(tensor_image)
            else:
                resized = letterbox(original, self.img_size, self.model.stride, auto=False)[0]
                resized = resized.transpose((2, 0, 1))[::-1]
                prepared.append(np.ascontiguousarray(resized))
            originals.append(original)

        if self.cvcuda_preprocessor is not None:
            tensor = torch.cat(prepared, dim=0)
        else:
            tensor = torch.from_numpy(np.stack(prepared, axis=0)).to(self.device)
            tensor = tensor.float() / 255.0
        predictions = self.model(tensor, augment=self.augment, visualize=self.visualize)
        predictions = non_max_suppression(
            predictions,
            self.conf_thres,
            self.iou_thres,
            self.classes,
            self.agnostic_nms,
            max_det=self.max_det,
        )

        grouped = []
        for original, detections_tensor in zip(originals, predictions):
            if len(detections_tensor):
                detections_tensor[:, :4] = scale_boxes(
                    tensor.shape[2:], detections_tensor[:, :4], original.shape
                ).round()
                detections, _ = self._decode_detection_rows(detections_tensor)
            else:
                detections = []
            grouped.append(detections)
        return grouped
