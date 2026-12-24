"""Exercise responsive layout in a separate Qt process for each scale."""
import os
from pathlib import Path
import subprocess
import sys

import pytest


@pytest.mark.parametrize("scale", ["1", "1.5", "2"])
def test_launcher_resizes_without_losing_settings(scale):
    script = """
from launcher import QApplication, MatchLauncher, Qt
QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
app = QApplication([])
window = MatchLauncher()
window.show()
window._select_settings_page(2)
assert abs(window.devicePixelRatioF() - float(sys.argv[1])) < 0.01
for width, height in [(1920, 1080), (1440, 900), (1366, 768), (1024, 640),
                      (800, 480), (640, 420), (1600, 900)]:
    window.resize(width, height)
    for _ in range(4):
        app.processEvents()
    assert (window.width(), window.height()) == (width, height)
    assert window.settings_pages.currentIndex() == window.page_selector.currentIndex() == 2
    assert window.settings_scroll.horizontalScrollBar().maximum() == 0
    if width < 1440:
        window.compact_workspace.setCurrentIndex(1)
        app.processEvents()
    assert window.operations.isVisible()
    assert window.operations.horizontalScrollBar().maximum() == 0
    if height >= 480:
        assert window.operations.verticalScrollBar().maximum() == 0
    for button in (window.save_button, window.calibrate_button, window.start_button, window.stop_button):
        assert button.isVisible()
        assert button.visibleRegion().boundingRect() == button.rect()
    if width < 1440:
        window.compact_workspace.setCurrentIndex(0)
"""
    subprocess.run(
        [sys.executable, "-c", "import sys\n" + script, scale],
        cwd=Path(__file__).resolve().parents[1],
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen", QT_SCALE_FACTOR=scale),
        check=True, timeout=30,
    )


def test_preview_skips_pose_and_match_settings():
    script = """
from unittest.mock import patch
from launcher import QApplication, MatchLauncher
app = QApplication([])
window = MatchLauncher()
for strategy in ('two_layer_mask', 'pnp_3d'):
    window.calibration_strategy.setCurrentIndex(window.calibration_strategy.findData(strategy))
    with patch('launcher.QProcess') as process, patch('launcher.clear_runtime_status'), patch.object(window, '_save_configuration') as save, patch.object(window, '_poll_status'):
        window.preview_button.click()
        save.assert_not_called()
        assert process.return_value.start.call_args.args[1] == ['-u', 'main.py', '--image-only']
        assert not window.preview_button.isEnabled()
        window.process = None
        window._set_action_state(False)
"""
    subprocess.run(
        [sys.executable, "-c", script],
        cwd=Path(__file__).resolve().parents[1],
        env=dict(os.environ, QT_QPA_PLATFORM="offscreen"),
        check=True, timeout=30,
    )
