import numpy as np
import pytest
import torch

from cuda_kernel_preprocess import CudaKernelPreprocessor
from cvcuda_preprocess import CVCudaPreprocessor


@pytest.mark.skipif(not torch.cuda.is_available(), reason="CUDA GPU is required")
@pytest.mark.parametrize(
    ("canvas_size", "roi_positions"),
    [
        (
            (640, 640),
            [
                (40, 30, 180, 140),
                (300, 50, 190, 150),
                (700, 40, 160, 130),
                (1000, 80, 190, 170),
                (60, 400, 170, 180),
                (330, 500, 180, 200),
                (690, 550, 180, 190),
                (1030, 620, 180, 190),
            ],
        ),
        (
            (640, 480),
            [
                (40, 30, 180, 140),
                (300, 50, 190, 150),
                (700, 40, 160, 130),
                (1000, 80, 190, 170),
                (60, 400, 170, 180),
                (330, 500, 180, 200),
                (690, 550, 180, 190),
                (1030, 620, 180, 190),
                (20, 780, 180, 180),
                (400, 800, 180, 180),
                (800, 820, 180, 180),
                (1050, 850, 180, 170),
            ],
        ),
    ],
)
def test_fused_kernel_matches_cvcuda(canvas_size, roi_positions):
    pytest.importorskip("cvcuda")
    image = np.random.default_rng(2027).integers(
        0, 256, size=(1024, 1280, 3), dtype=np.uint8
    )
    device = torch.device("cuda:0")
    cvcuda = CVCudaPreprocessor(device)
    kernel = CudaKernelPreprocessor(device)

    expected = cvcuda.pack_rois(
        image, roi_positions, canvas_size, include_display=True
    )
    output_buffer = torch.empty(
        (1, 3, 1280, 1280), dtype=torch.float32, device=device
    )
    actual = kernel.pack_rois(
        image,
        roi_positions,
        canvas_size,
        target_shape=(1280, 1280),
        stride=32,
        auto=False,
        include_display=True,
        output_buffer=output_buffer,
    )

    assert len(actual) == len(expected)
    if len(actual) == 1:
        assert actual[0][0].data_ptr() == output_buffer.data_ptr()
    else:
        assert all(item[0].data_ptr() != output_buffer.data_ptr() for item in actual)
        assert len({item[0].data_ptr() for item in actual}) == len(actual)
    for (canvas, expected_rois, expected_display), (
        prepared, actual_rois, actual_display
    ) in zip(expected, actual):
        reference = cvcuda.prepare_chw(
            canvas, (1280, 1280), stride=32, auto=False
        )
        assert actual_rois == expected_rois
        np.testing.assert_array_equal(actual_display, expected_display)
        torch.testing.assert_close(prepared, reference, rtol=0, atol=0)
