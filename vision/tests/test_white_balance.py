import numpy as np

from mindvision_camera import AutoWhiteBalance


def test_balance_excludes_lights_and_clipped_pixels():
    image = np.full((128, 128, 3), [120, 90, 75], dtype=np.uint8)
    image[:32] = [0, 0, 255]
    image[32:64] = [255, 255, 200]
    balance = AutoWhiteBalance()
    balance.apply(image)
    assert np.all(image[64:] == 90)
    assert np.all(image[:32] == [0, 0, 255])
    gains = balance.gains.copy()
    balance.apply(np.zeros_like(image))
    np.testing.assert_array_equal(balance.gains, gains)


def test_no_neutral_reference_preserves_first_frame():
    image = np.full((128, 128, 3), [210, 30, 30], dtype=np.uint8)
    AutoWhiteBalance().apply(image)
    assert np.all(image == [210, 30, 30])
