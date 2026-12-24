import argparse
import importlib.util
import json
import os
import sys
import time
from datetime import datetime
from pathlib import Path
from urllib.error import URLError
from urllib.request import Request, urlopen


def _force_pyqt5_qt_plugin_path():
    spec = importlib.util.find_spec("PyQt5")
    if not spec or not spec.origin:
        return
    pyqt_directory = Path(spec.origin).resolve().parent
    plugins = pyqt_directory / "Qt5" / "plugins"
    if plugins.is_dir():
        os.environ["QT_QPA_PLATFORM_PLUGIN_PATH"] = str(plugins)
    os.environ.pop("QT_PLUGIN_PATH", None)


_force_pyqt5_qt_plugin_path()

from serial.tools import list_ports

from PyQt5.QtCore import QProcess, QProcessEnvironment, QSize, Qt, QTimer
from PyQt5.QtGui import QColor, QFont, QPainter, QPen
from PyQt5.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QStackedWidget,
    QSizePolicy,
    QSpinBox,
    QStyle,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from calibration_presets import (
    DEFAULT_PRESET_PATH,
    PRESET_ENVIRONMENT_VARIABLE,
    CalibrationPresetError,
    list_presets,
)
from config_editor import load_config, update_config_values
from recording_storage import suggest_recording_storage
from runtime_status import clear_runtime_status, read_runtime_status
from map_assets import simulation_pose_path, apply_map_runtime, map_binding, default_preset_name
from camera_calibration import validate_map_calibration


PROJECT_ROOT = Path(__file__).resolve().parent
REPO_ROOT = PROJECT_ROOT.parent
CONFIG_PATH = PROJECT_ROOT / "config.yaml"
RADIO_CONFIG_PATH = PROJECT_ROOT.parent / "radio" / "apps" / "match_rx" / "config.yaml"
RADIO_DEVICE_DISCOVERY_SCRIPT = PROJECT_ROOT / "radio_device_discovery.py"
REFEREE_FRESH_SECONDS = 2.0


APP_STYLE = """
QWidget {
    color: #17212b;
    font-family: "Noto Sans CJK SC", "Microsoft YaHei", sans-serif;
    font-size: 18px;
}
QMainWindow, QWidget#central {
    background: #edf1f2;
}
QFrame#header {
    background: #14262c;
    border: 0;
    border-bottom: 3px solid #2d8877;
}
QLabel#brand {
    color: #ffffff;
    font-size: 28px;
    font-weight: 700;
}
QLabel#subtitle, QLabel#clock {
    color: #aebbc5;
}
QLabel#subtitle {
    font-size: 16px;
}
QFrame#statusBand {
    background: #f8fafb;
    border-bottom: 1px solid #d7dde1;
}
QFrame#statusItem {
    background: #ffffff;
    border: 1px solid #dce3e6;
    border-radius: 8px;
}
QLabel#statusTitle {
    color: #697781;
    font-size: 14px;
}
QLabel#statusValue {
    color: #17212b;
    font-size: 16px;
    font-weight: 600;
}
QFrame#section {
    background: #ffffff;
    border: 1px solid #d7e0e3;
    border-radius: 9px;
}
QFrame#settingsShell {
    background: #ffffff;
    border: 1px solid #d7e0e3;
    border-radius: 11px;
}
QWidget#settingsContent {
    background: #f2f5f6;
}
QFrame#settingsNav {
    background: #172c32;
    border-radius: 8px;
}
QLabel#navTitle {
    color: #ffffff;
    font-size: 20px;
    font-weight: 700;
}
QLabel#navHint {
    color: #9eb0b5;
    font-size: 13px;
    letter-spacing: 1px;
}
QPushButton#settingsNavItem {
    color: #c4d0d3;
    text-align: left;
    min-height: 58px;
    padding: 0 14px;
    background: transparent;
    border: 0;
    border-radius: 6px;
    font-size: 17px;
}
QPushButton#settingsNavItem:hover {
    color: #ffffff;
    background: #213c42;
}
QPushButton#settingsNavItem:checked {
    color: #ffffff;
    background: #28534d;
    border-left: 3px solid #58b8a6;
}
QLabel#sectionTitle {
    color: #34424d;
    font-size: 20px;
    font-weight: 700;
}
QLineEdit, QSpinBox, QDoubleSpinBox {
    min-height: 48px;
    min-width: 0;
    padding: 0 11px;
    background: #ffffff;
    border: 1px solid #c6d1d5;
    border-radius: 7px;
    selection-background-color: #247f6b;
}
QLineEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border: 2px solid #247f6b;
}
QComboBox {
    min-height: 52px;
    min-width: 0;
    padding: 0 42px 0 14px;
    color: #1d3036;
    background: #ffffff;
    border: 1px solid #c6d1d5;
    border-radius: 8px;
    selection-background-color: #dcefe9;
}
QComboBox:hover {
    background: #fbfdfd;
    border-color: #8ba2a5;
}
QComboBox:focus {
    border: 2px solid #247f6b;
}
QComboBox:disabled {
    color: #8c999d;
    background: #eef2f3;
    border-color: #d7dfe1;
}
QComboBox::drop-down {
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 40px;
    background: #f1f6f5;
    border-left: 1px solid #d7e1e1;
    border-top-right-radius: 7px;
    border-bottom-right-radius: 7px;
}
QComboBox::drop-down:hover {
    background: #e2efec;
}
QComboBox QAbstractItemView {
    color: #1d3036;
    background: #ffffff;
    border: 1px solid #c8d4d7;
    outline: 0;
    padding: 7px;
    selection-background-color: #e2f1ed;
    selection-color: #155f53;
}
QComboBox QAbstractItemView::item {
    min-height: 42px;
    padding: 9px 12px;
    border-radius: 5px;
}
QCheckBox {
    spacing: 11px;
    min-height: 36px;
}
QCheckBox::indicator {
    width: 23px;
    height: 23px;
}
QPushButton {
    min-height: 52px;
    padding: 0 20px;
    border: 1px solid #c6d2d5;
    border-radius: 8px;
    background: #ffffff;
    font-weight: 600;
}
QPushButton:hover {
    background: #f1f7f6;
    border-color: #88a29f;
}
QPushButton:pressed {
    background: #dce9e6;
    border-color: #6b8c87;
}
QPushButton:disabled {
    color: #9ba5ab;
    background: #eef1f2;
    border-color: #d7dfe1;
}
QPushButton:focus {
    border: 2px solid #247f6b;
}
QPushButton#redSide, QPushButton#blueSide {
    min-height: 58px;
    font-size: 20px;
}
QPushButton#redSide {
    color: #a8333e;
    background: #fff9f9;
    border-color: #e9c3c6;
}
QPushButton#blueSide {
    color: #205e92;
    background: #f7fbff;
    border-color: #bfd5e8;
}
QPushButton#redSide:checked {
    color: #ffffff;
    background: #bd3d49;
    border-color: #a42f3b;
}
QPushButton#blueSide:checked {
    color: #ffffff;
    background: #286fa9;
    border-color: #1f5e91;
}
QPushButton#saveButton {
    color: #185f51;
    background: #f7fbfa;
    border-color: #9bbeb6;
}
QPushButton#saveButton:hover {
    color: #104f44;
    background: #e8f4f0;
}
QPushButton#iconButton {
    min-width: 52px;
    min-height: 52px;
    padding: 0;
    border-radius: 8px;
    background: #f7fafb;
}
QPushButton#calibrateButton {
    color: #24434a;
    background: #e8f0f1;
    border-color: #c3d3d6;
    min-height: 60px;
    font-size: 20px;
}
QPushButton#calibrateButton:hover {
    background: #dce9eb;
    border-color: #9db8bd;
}
QPushButton#startButton {
    color: #ffffff;
    background: #1d7969;
    border-color: #155f53;
    min-height: 68px;
    font-size: 22px;
}
QPushButton#startButton:hover {
    background: #176957;
    border-color: #104e43;
}
QPushButton#stopButton {
    color: #a62f39;
    background: #fff7f7;
    border-color: #e1a6ab;
    min-height: 56px;
}
QPushButton#stopButton:enabled {
    color: #ffffff;
    background: #b93b46;
    border-color: #a32d38;
}
QPushButton#stopButton:enabled:hover {
    background: #a92e3a;
}
QPlainTextEdit {
    background: #142127;
    color: #d6e0e5;
    border: 1px solid #263940;
    border-radius: 8px;
    padding: 14px;
    font-family: "JetBrains Mono", "Noto Sans Mono CJK SC", monospace;
    font-size: 16px;
}
QScrollArea {
    border: 0;
    background: transparent;
}
QTabWidget::pane {
    background: #ffffff;
    border: 1px solid #d7e0e3;
    border-radius: 8px;
    top: -1px;
}
QTabBar::tab {
    min-height: 50px;
    padding: 0 26px;
    color: #53636b;
    background: #e4eaec;
    border: 1px solid #d7e0e3;
    border-bottom: 0;
    border-top-left-radius: 7px;
    border-top-right-radius: 7px;
}
QTabBar::tab:selected {
    color: #155f53;
    background: #ffffff;
    font-weight: 700;
}
QSplitter::handle {
    background: #dbe3e5;
}
QSplitter::handle:horizontal {
    width: 7px;
}
"""


class StyledComboBox(QComboBox):
    """Consistent combo box with an explicit disclosure chevron."""

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        color = "#91a0a4" if self.isEnabled() else "#aeb8bb"
        painter.setPen(
            QPen(QColor(color), 1.7, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
        )
        center_x = self.width() - 17
        center_y = self.height() // 2
        painter.drawLine(center_x - 3, center_y - 1, center_x, center_y + 2)
        painter.drawLine(center_x, center_y + 2, center_x + 3, center_y - 1)
        painter.end()


class StatusIndicator(QFrame):
    COLORS = {
        "neutral": "#8b989f",
        "good": "#25866f",
        "warning": "#d08a22",
        "bad": "#c73b47",
        "blue": "#2877bd",
    }

    def __init__(self, title, parent=None):
        super().__init__(parent)
        self.setObjectName("statusItem")
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setMinimumHeight(82)

        self.dot = QLabel()
        self.dot.setFixedSize(15, 15)
        title_label = QLabel(title)
        title_label.setObjectName("statusTitle")
        self.value_label = QLabel("待检测")
        self.value_label.setObjectName("statusValue")
        self.value_label.setWordWrap(True)

        text_layout = QVBoxLayout()
        text_layout.setContentsMargins(0, 0, 0, 0)
        text_layout.setSpacing(2)
        text_layout.addWidget(title_label)
        text_layout.addWidget(self.value_label)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(20, 13, 20, 13)
        layout.setSpacing(13)
        layout.addWidget(self.dot)
        layout.addLayout(text_layout)
        self.set_status("待检测", "neutral")

    def set_status(self, text, level="neutral"):
        color = self.COLORS.get(level, self.COLORS["neutral"])
        self.dot.setStyleSheet(f"background: {color}; border-radius: 7px;")
        self.value_label.setText(text)


class MatchLauncher(QMainWindow):
    def __init__(self):
        super().__init__()
        self.process = None
        self.process_kind = None
        self.radio_scan_process = None
        self.radio_scan_timeout = QTimer(self)
        self.radio_scan_timeout.setSingleShot(True)
        self.radio_scan_timeout.timeout.connect(self._stop_rx_device_scan_if_needed)
        self.serial_devices = set()
        self.config = apply_map_runtime(load_config(CONFIG_PATH))

        self.setWindowTitle("比赛控制中心")
        self._size_for_available_screen()
        self.setStyleSheet(APP_STYLE)
        self._build_ui()
        self._load_settings()
        self._connect_signals()

        self.poll_timer = QTimer(self)
        self.poll_timer.timeout.connect(self._poll_status)
        self.poll_timer.start(800)
        self.clock_timer = QTimer(self)
        self.clock_timer.timeout.connect(self._update_clock)
        self.clock_timer.start(1000)
        self._update_clock()
        self._poll_status()
        self._append_log("比赛启动台已就绪")

    def _size_for_available_screen(self):
        # Avoid the previous layout's minimum size blocking a switch to compact mode.
        self.setMinimumSize(480, 320)
        screen = QApplication.primaryScreen()
        available = screen.availableGeometry() if screen is not None else None
        if not available or not available.isValid():
            self.resize(1440, 900)
            return

        width = min(1540, int(available.width() * 0.94))
        height = min(980, int(available.height() * 0.90))
        self.resize(width, height)
        self.move(available.center().x() - width // 2, available.center().y() - height // 2)

    def _build_ui(self):
        central = QWidget()
        central.setObjectName("central")
        self.setCentralWidget(central)
        page = QVBoxLayout(central)
        page.setContentsMargins(0, 0, 0, 0)
        page.setSpacing(0)

        header = QFrame()
        header.setObjectName("header")
        self.header = header
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(30, 16, 30, 16)

        brand_layout = QVBoxLayout()
        brand_layout.setSpacing(2)
        brand = QLabel("比赛控制中心")
        brand.setObjectName("brand")
        subtitle = QLabel("视觉系统 · 比赛配置与运行监控")
        subtitle.setObjectName("subtitle")
        brand_layout.addWidget(brand)
        brand_layout.addWidget(subtitle)
        self.clock_label = QLabel()
        self.clock_label.setObjectName("clock")
        self.clock_label.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.clock_label.setFont(QFont(self.clock_label.font().family(), 19, QFont.DemiBold))
        header_layout.addLayout(brand_layout)
        header_layout.addStretch()
        header_layout.addWidget(self.clock_label)
        page.addWidget(header)

        status_band = QFrame()
        status_band.setObjectName("statusBand")
        status_layout = QHBoxLayout(status_band)
        status_layout.setContentsMargins(16, 10, 16, 10)
        status_layout.setSpacing(12)
        self.program_status = StatusIndicator("运行状态")
        self.camera_status = StatusIndicator("相机状态")
        self.referee_status = StatusIndicator("裁判系统")
        status_layout.addWidget(self.program_status)
        status_layout.addWidget(self.camera_status)
        status_layout.addWidget(self.referee_status)
        page.addWidget(status_band)

        self.workspace_stack = QStackedWidget()
        page.addWidget(self.workspace_stack, 1)

        self.settings_scroll = QScrollArea()
        self.settings_scroll.setWidgetResizable(True)
        self.settings_scroll.setMinimumWidth(0)
        self.settings_scroll.setFrameShape(QFrame.NoFrame)
        settings_widget = QWidget()
        settings_widget.setObjectName("settingsContent")
        settings_layout = QVBoxLayout(settings_widget)
        settings_layout.setContentsMargins(3, 3, 3, 3)
        self.settings_pages = QStackedWidget()
        settings_layout.addWidget(self.settings_pages)

        match_section, match_form = self._make_section("比赛设置")
        self.red_side = QPushButton("己方红方")
        self.red_side.setObjectName("redSide")
        self.red_side.setCheckable(True)
        self.blue_side = QPushButton("己方蓝方")
        self.blue_side.setObjectName("blueSide")
        self.blue_side.setCheckable(True)
        self.side_group = QButtonGroup(self)
        self.side_group.setExclusive(True)
        self.side_group.addButton(self.red_side)
        self.side_group.addButton(self.blue_side)
        side_row = QWidget()
        side_layout = QHBoxLayout(side_row)
        side_layout.setContentsMargins(0, 0, 0, 0)
        side_layout.setSpacing(12)
        side_layout.addWidget(self.red_side)
        side_layout.addWidget(self.blue_side)
        match_form.addRow("己方阵营", side_row)

        self.camera_mode = StyledComboBox()
        self.camera_mode.addItem("迈德威视 MV-SUA133GC-T", "mindvision")
        self.camera_mode.addItem("海康工业相机", "hik")
        self.camera_mode.addItem("USB 相机", "video")
        self.camera_mode.addItem("测试视频 / 图片", "test")
        match_form.addRow("图像输入", self.camera_mode)
        self.preview_button = QPushButton("无场地识别调试")
        self.preview_button.setToolTip("只显示相机识别画面，不定位、不发送、不录像")
        self.preview_button.clicked.connect(lambda: self._start_process("preview"))
        match_form.addRow(self.preview_button)

        self.algorithm_mode = StyledComboBox()
        self.algorithm_mode.addItem("2131aef 视觉识别链路（默认）", "legacy")
        self.algorithm_mode.addItem("车辆跟踪 + 批量装甲板（可选）", "hkust_tracker")
        self.algorithm_mode.setToolTip("默认使用 2131aef 的完整视觉识别链路")
        match_form.addRow("识别算法", self.algorithm_mode)

        toggles = QWidget()
        toggle_layout = QGridLayout(toggles)
        toggle_layout.setContentsMargins(0, 0, 0, 0)
        toggle_layout.setHorizontalSpacing(18)
        toggle_layout.setVerticalSpacing(8)
        self.multi_car = QCheckBox("多车识别")
        self.record_video_checkbox = QCheckBox("录制视觉画面 + 地图 + 原始输入")
        self.record_video_checkbox.setToolTip(
            "启动比赛后同步录制地图、处理后相机和去畸变/识别叠加前的原始输入；优先写入已挂载外接硬盘"
        )
        self.blind_zone = QCheckBox("盲区预测")
        toggle_layout.addWidget(self.multi_car, 0, 0)
        toggle_layout.addWidget(self.record_video_checkbox, 0, 1, 1, 2)
        toggle_layout.addWidget(self.blind_zone, 1, 0)
        match_form.addRow("运行选项", toggles)

        self.recording_path = QLineEdit()
        self.recording_path.setPlaceholderText("请选择录像存储目录")
        self.recording_path.setToolTip("每场录像会保存到此目录下带统一 match_run_id 的子目录")
        self.browse_recording_button = QPushButton("选择…")
        self.browse_recording_button.setIcon(
            self.style().standardIcon(QStyle.SP_DirOpenIcon)
        )
        self.browse_recording_button.setIconSize(QSize(24, 24))
        self.browse_recording_button.setToolTip("选择录像存储目录")
        recording_path_row = QWidget()
        recording_path_layout = QHBoxLayout(recording_path_row)
        recording_path_layout.setContentsMargins(0, 0, 0, 0)
        recording_path_layout.setSpacing(10)
        recording_path_layout.addWidget(self.recording_path, 1)
        recording_path_layout.addWidget(self.browse_recording_button)
        match_form.addRow("录像目录", recording_path_row)

        self.filter_type = StyledComboBox()
        self.filter_type.addItem("滑动窗口", "sliding_window")
        self.filter_type.addItem("混合门控卡尔曼", "hybrid_gated_kalman")
        match_form.addRow("位置滤波", self.filter_type)
        self.vulnerability_mode = StyledComboBox()
        self.vulnerability_mode.addItem("视觉端已关闭（无线电负责）", "disabled")
        self.vulnerability_mode.setEnabled(False)
        self.vulnerability_mode.setToolTip("视觉端双倍易伤决策已关闭，后续由无线电程序负责")
        match_form.addRow("双倍易伤", self.vulnerability_mode)
        self._add_settings_page(match_section)

        serial_section, serial_form = self._make_section("裁判系统与设备")
        self.referee_mode = StyledComboBox()
        self.referee_mode.addItem("无线电 ROS2（比赛默认）", "radio_ros")
        self.referee_mode.addItem("视觉直连串口（legacy）", "legacy_serial")
        serial_form.addRow("裁判通信模式", self.referee_mode)

        self.serial_port = StyledComboBox()
        self.serial_port.setEditable(True)
        self.serial_port.setInsertPolicy(QComboBox.NoInsert)
        self.refresh_ports_button = QPushButton()
        self.refresh_ports_button.setObjectName("iconButton")
        self.refresh_ports_button.setIcon(self.style().standardIcon(QStyle.SP_BrowserReload))
        self.refresh_ports_button.setIconSize(QSize(24, 24))
        self.refresh_ports_button.setFixedWidth(52)
        self.refresh_ports_button.setToolTip("刷新串口设备")
        port_row = QWidget()
        port_layout = QHBoxLayout(port_row)
        port_layout.setContentsMargins(0, 0, 0, 0)
        port_layout.setSpacing(10)
        port_layout.addWidget(self.serial_port, 1)
        port_layout.addWidget(self.refresh_ports_button)
        serial_form.addRow("串口端口", port_row)
        self.serial_port_row = port_row
        self.serial_port_label = serial_form.labelForField(port_row)

        self.camera_serial = QLineEdit()
        self.camera_serial.setPlaceholderText("留空则使用第一台海康相机")
        serial_form.addRow("相机序列号", self.camera_serial)
        self.camera_serial_label = serial_form.labelForField(self.camera_serial)

        camera_params = QWidget()
        camera_params_layout = QHBoxLayout(camera_params)
        camera_params_layout.setContentsMargins(0, 0, 0, 0)
        camera_params_layout.setSpacing(12)
        self.exposure = QDoubleSpinBox()
        self.exposure.setRange(10.0, 1000000.0)
        self.exposure.setDecimals(1)
        self.exposure.setSingleStep(500.0)
        self.exposure.setSuffix(" us")
        self.gain = QDoubleSpinBox()
        self.gain.setRange(0.0, 48.0)
        self.gain.setDecimals(1)
        self.gain.setSingleStep(0.5)
        self.gain.setSuffix(" dB")
        camera_params_layout.addWidget(self.exposure)
        camera_params_layout.addWidget(self.gain)
        serial_form.addRow("曝光 / 增益", camera_params)

        self.rx1_device = StyledComboBox()
        self.rx2_device = StyledComboBox()
        self.rx3_device = StyledComboBox()
        self.rx3_enabled = QCheckBox("启用 RX3 对方信息波接收")
        self.rx_device_status = QLabel("尚未扫描接收设备。RX1/RX2 为必选，RX3 可选。")
        self.rx_device_status.setWordWrap(True)
        serial_form.addRow("RX1 信息波接收设备", self.rx1_device)
        serial_form.addRow("RX2 干扰波接收设备", self.rx2_device)
        serial_form.addRow("RX3 对方信息波接收设备", self.rx3_device)
        serial_form.addRow("第三路接收", self.rx3_enabled)
        rx_device_actions = QWidget()
        rx_device_actions_layout = QHBoxLayout(rx_device_actions)
        rx_device_actions_layout.setContentsMargins(0, 0, 0, 0)
        rx_device_actions_layout.setSpacing(10)
        self.refresh_rx_devices_button = QPushButton("刷新设备")
        self.apply_rx_devices_button = QPushButton("应用并重启 RX")
        self.apply_rx_devices_button.setObjectName("startButton")
        rx_device_actions_layout.addWidget(self.refresh_rx_devices_button)
        rx_device_actions_layout.addWidget(self.apply_rx_devices_button, 1)
        serial_form.addRow("无线电接收设备", rx_device_actions)
        serial_form.addRow("设备状态", self.rx_device_status)
        self._add_settings_page(serial_section)

        calibration_section, calibration_form = self._make_section("标定与测试")
        self.calibration_strategy = StyledComboBox()
        self.calibration_strategy.addItem("双层掩码（当前可用）", "two_layer_mask")
        self.calibration_strategy.addItem("三维 PnP（研发验证）", "pnp_3d")
        calibration_form.addRow("标定策略", self.calibration_strategy)
        self.calibration_strategy_status = QLabel()
        self.calibration_strategy_status.setWordWrap(True)
        calibration_form.addRow(self.calibration_strategy_status)

        self.pnp_form_rows = []

        def add_pnp_row(label, field):
            calibration_form.addRow(label, field)
            self.pnp_form_rows.append((calibration_form.labelForField(field), field))

        pnp_config = self.config.get("calibration", {}).get("pnp", {})
        self.pnp_pairs_path = QLineEdit(str(pnp_config.get(
            "pairs_path", "tool/data/map2027/step-landmarks-v1.json")))
        self.pnp_pairs_browse = QPushButton("选择…")
        self.pnp_pairs_browse.clicked.connect(self._browse_pnp_pairs)
        add_pnp_row("PnP 地标配对 JSON", self._make_path_row(
            self.pnp_pairs_path, self.pnp_pairs_browse))

        self.pnp_intrinsics_session = QLineEdit(str(pnp_config.get(
            "intrinsics_session", "tool/data/intrinsics/20261119T092303Z-c2e877ea")))
        self.pnp_intrinsics_browse = QPushButton("选择…")
        self.pnp_intrinsics_browse.clicked.connect(self._browse_pnp_intrinsics)
        add_pnp_row("候选内参采集目录", self._make_path_row(
            self.pnp_intrinsics_session, self.pnp_intrinsics_browse))

        self.pnp_pose_path = QLineEdit(str(pnp_config.get(
            "pose_path", "tool/data/map2027/pnp-pose-{side}.json")))
        self.pnp_pose_path.textChanged.connect(self._update_calibration_strategy_fields)
        self.pnp_pose_browse = QPushButton("保存到…")
        self.pnp_pose_browse.clicked.connect(self._browse_pnp_pose)
        add_pnp_row("PnP 位姿输出", self._make_path_row(
            self.pnp_pose_path, self.pnp_pose_browse))

        self.pnp_allow_intrinsics_resize = QCheckBox(
            "允许按图片尺寸缩放 K（仅测试，不能用于现场验收）")
        self.pnp_allow_intrinsics_resize.setChecked(bool(
            pnp_config.get("allow_intrinsics_resize", True)))
        add_pnp_row("内参尺寸", self.pnp_allow_intrinsics_resize)
        self.pnp_allow_test_fallback = QCheckBox(
            "RANSAC 失败时允许全拟合点回退（仅测试）")
        self.pnp_allow_test_fallback.setChecked(bool(
            pnp_config.get("allow_test_fallback", True)))
        add_pnp_row("测试回退", self.pnp_allow_test_fallback)
        self.pnp_undistorted_pixels = QCheckBox(
            "配对像素来自同一 K 的 remap 输出（使用零 D）")
        self.pnp_undistorted_pixels.setChecked(bool(
            pnp_config.get("undistorted_pixels", False)))
        add_pnp_row("像素图像域", self.pnp_undistorted_pixels)
        self.pnp_raycast = QCheckBox("求解后加载完整场地网格，验证像素到地形首交（内存占用较大）")
        self.pnp_raycast.setChecked(bool(pnp_config.get("raycast", True)))
        add_pnp_row("求交验证", self.pnp_raycast)

        self.map_profile_status = QLabel()
        self.map_profile_status.setWordWrap(True)
        calibration_form.addRow('地图档案', self.map_profile_status)
        self.calibration_preset = StyledComboBox()
        self.refresh_presets_button = QPushButton()
        self.refresh_presets_button.setObjectName("iconButton")
        self.refresh_presets_button.setIcon(
            self.style().standardIcon(QStyle.SP_BrowserReload)
        )
        self.refresh_presets_button.setIconSize(QSize(24, 24))
        self.refresh_presets_button.setFixedWidth(52)
        self.refresh_presets_button.setToolTip("刷新地图预制方案")
        preset_row = QWidget()
        preset_layout = QHBoxLayout(preset_row)
        preset_layout.setContentsMargins(0, 0, 0, 0)
        preset_layout.setSpacing(10)
        preset_layout.addWidget(self.calibration_preset, 1)
        preset_layout.addWidget(self.refresh_presets_button)
        calibration_form.addRow("地图预制", preset_row)

        self.points_per_layer = QSpinBox()
        self.points_per_layer.setRange(4, 12)
        self.points_per_layer.setSuffix(" 点 / 层")
        calibration_form.addRow("标定点数", self.points_per_layer)
        self.run_after_save = QCheckBox("保存标定后自动进入比赛")
        calibration_form.addRow("完成后", self.run_after_save)

        self.test_video = QLineEdit()
        self.test_video.setPlaceholderText("留空时使用静态测试图片")
        self.browse_video_button = QPushButton()
        self.browse_video_button.setObjectName("iconButton")
        self.browse_video_button.setIcon(self.style().standardIcon(QStyle.SP_DirOpenIcon))
        self.browse_video_button.setIconSize(QSize(24, 24))
        self.browse_video_button.setFixedWidth(52)
        self.browse_video_button.setToolTip("选择测试视频")
        video_row = QWidget()
        video_layout = QHBoxLayout(video_row)
        video_layout.setContentsMargins(0, 0, 0, 0)
        video_layout.setSpacing(10)
        video_layout.addWidget(self.test_video, 1)
        video_layout.addWidget(self.browse_video_button)
        calibration_form.addRow("测试视频", video_row)
        self._add_settings_page(calibration_section)
        self.settings_scroll.setWidget(settings_widget)

        self.settings_nav = QFrame()
        self.settings_nav.setObjectName("settingsNav")
        self.settings_nav.setFixedWidth(220)
        nav_layout = QVBoxLayout(self.settings_nav)
        nav_layout.setContentsMargins(16, 22, 16, 18)
        nav_layout.setSpacing(10)
        nav_title = QLabel("配置导航")
        nav_title.setObjectName("navTitle")
        nav_hint = QLabel("MATCH SETUP")
        nav_hint.setObjectName("navHint")
        nav_layout.addWidget(nav_title)
        nav_layout.addWidget(nav_hint)
        nav_layout.addSpacing(10)
        self.settings_nav_group = QButtonGroup(self)
        self.settings_nav_group.setExclusive(True)
        self.settings_nav_buttons = []
        titles = ("比赛参数", "设备与通信", "标定与测试")
        self.page_selector = QComboBox()
        self.page_selector.addItems(titles)
        self.page_selector.currentIndexChanged.connect(self._select_settings_page)
        settings_layout.insertWidget(0, self.page_selector)
        for index, title in enumerate(titles):
            button = QPushButton(f"{index + 1:02d}    {title}")
            button.setObjectName("settingsNavItem")
            button.setCheckable(True)
            button.clicked.connect(
                lambda checked=False, page_index=index: self._select_settings_page(page_index)
            )
            self.settings_nav_group.addButton(button, index)
            self.settings_nav_buttons.append(button)
            nav_layout.addWidget(button)
        nav_layout.addStretch()
        self.settings_nav_buttons[0].setChecked(True)

        self.settings_shell = QFrame()
        self.settings_shell.setObjectName("settingsShell")
        settings_shell_layout = QHBoxLayout(self.settings_shell)
        settings_shell_layout.setContentsMargins(12, 12, 12, 12)
        settings_shell_layout.setSpacing(14)
        settings_shell_layout.addWidget(self.settings_nav)
        settings_shell_layout.addWidget(self.settings_scroll, 1)

        operations = QWidget()
        self.operations = QScrollArea()
        self.operations.setFrameShape(QFrame.NoFrame)
        self.operations.setWidgetResizable(True)
        self.operations.setWidget(operations)
        operations.setMinimumWidth(0)
        operations_layout = QVBoxLayout(operations)
        operations_layout.setContentsMargins(2, 2, 2, 2)
        operations_layout.setSpacing(14)

        actions_section = QFrame()
        actions_section.setObjectName("section")
        actions_layout = QVBoxLayout(actions_section)
        actions_layout.setContentsMargins(20, 18, 20, 20)
        actions_layout.setSpacing(12)
        action_title = QLabel("比赛控制")
        action_title.setObjectName("sectionTitle")
        self.action_title = action_title
        actions_layout.addWidget(action_title)

        self.save_button = QPushButton("保存比赛配置")
        self.save_button.setObjectName("saveButton")
        self.save_button.setIcon(self.style().standardIcon(QStyle.SP_DialogSaveButton))
        self.save_button.setIconSize(QSize(24, 24))
        self.calibrate_button = QPushButton("开始标定")
        self.calibrate_button.setObjectName("calibrateButton")
        self.calibrate_button.setIcon(self.style().standardIcon(QStyle.SP_FileDialogDetailedView))
        self.calibrate_button.setIconSize(QSize(24, 24))
        self.start_button = QPushButton("启动比赛主程序")
        self.start_button.setObjectName("startButton")
        self.start_button.setIcon(self.style().standardIcon(QStyle.SP_MediaPlay))
        self.start_button.setIconSize(QSize(26, 26))
        self.stop_button = QPushButton("停止当前程序")
        self.stop_button.setObjectName("stopButton")
        self.stop_button.setIcon(self.style().standardIcon(QStyle.SP_MediaStop))
        self.stop_button.setIconSize(QSize(24, 24))
        self.stop_button.setEnabled(False)
        self.action_grid = QGridLayout()
        self.action_grid.setSpacing(12)
        actions_layout.addLayout(self.action_grid)
        self._action_columns = None
        operations_layout.addWidget(actions_section)

        log_title = QLabel("实时输出")
        log_title.setObjectName("sectionTitle")
        self.log_title = log_title
        operations_layout.addWidget(log_title)
        self.log_output = QPlainTextEdit()
        self.log_output.setReadOnly(True)
        self.log_output.setMaximumBlockCount(1500)
        operations_layout.addWidget(self.log_output, 1)

        self.wide_workspace = QWidget()
        wide_layout = QVBoxLayout(self.wide_workspace)
        wide_layout.setContentsMargins(22, 18, 22, 20)
        self.workspace_splitter = QSplitter(Qt.Horizontal)
        self.workspace_splitter.setChildrenCollapsible(False)
        self.workspace_splitter.setHandleWidth(7)
        self.workspace_splitter.addWidget(self.settings_shell)
        self.workspace_splitter.addWidget(self.operations)
        self.workspace_splitter.setStretchFactor(0, 6)
        self.workspace_splitter.setStretchFactor(1, 4)
        self.workspace_splitter.setSizes([680, 450])
        wide_layout.addWidget(self.workspace_splitter)

        self.compact_workspace = QTabWidget()
        self.compact_workspace.setDocumentMode(True)
        self.compact_workspace.setContentsMargins(12, 8, 12, 12)
        self._workspace_mode = None
        self.workspace_stack.addWidget(self.wide_workspace)
        self.workspace_stack.addWidget(self.compact_workspace)
        self._adapt_workspace()

    @staticmethod
    def _make_section(title):
        section = QFrame()
        section.setObjectName("section")
        layout = QVBoxLayout(section)
        layout.setContentsMargins(18, 15, 18, 18)
        layout.setSpacing(11)
        heading = QLabel(title)
        heading.setObjectName("sectionTitle")
        layout.addWidget(heading)
        form = QFormLayout()
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(22)
        form.setVerticalSpacing(12)
        form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        form.setRowWrapPolicy(QFormLayout.WrapLongRows)
        form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        layout.addLayout(form)
        return section, form

    def _adapt_workspace(self):
        compact = self.width() < 1440
        narrow = self.width() < 960 or self.height() < 520
        self.action_title.setVisible(self.height() >= 560)
        self.log_title.setVisible(self.height() >= 560)
        short = self.height() < 800
        self.header.setVisible(not short and not narrow)
        self.settings_nav.setVisible(not narrow)
        self.page_selector.setVisible(narrow)
        columns = 2 if compact and self.width() >= 640 and self.height() < 900 else 1
        if columns != self._action_columns:
            buttons = (self.save_button, self.calibrate_button, self.start_button, self.stop_button)
            for index, button in enumerate(buttons):
                self.action_grid.addWidget(button, index // columns, index % columns)
            self._action_columns = columns
        self._set_workspace_mode(compact)

    def _set_workspace_mode(self, compact):
        mode = "compact" if compact else "wide"
        if self._workspace_mode == mode:
            return

        while self.compact_workspace.count():
            self.compact_workspace.removeTab(0)

        self.settings_shell.setParent(None)
        self.operations.setParent(None)
        if compact:
            self.compact_workspace.addTab(self.settings_shell, "参数配置")
            self.compact_workspace.addTab(self.operations, "操作与日志")
            self.workspace_stack.setCurrentWidget(self.compact_workspace)
        else:
            self.workspace_splitter.addWidget(self.settings_shell)
            self.workspace_splitter.addWidget(self.operations)
            self.settings_shell.show()
            self.operations.show()
            self.workspace_stack.setCurrentWidget(self.wide_workspace)
            QTimer.singleShot(0, self._apply_splitter_sizes)
        self._workspace_mode = mode

    def _apply_splitter_sizes(self):
        if self._workspace_mode != "wide" or self.workspace_splitter.width() <= 0:
            return
        total_width = self.workspace_splitter.width()
        settings_width = int(total_width * 0.66)
        self.workspace_splitter.setSizes([settings_width, total_width - settings_width])

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if all(
            hasattr(self, name)
            for name in (
                "workspace_stack",
                "compact_workspace",
                "settings_shell",
                "operations",
                "workspace_splitter",
            )
        ):
            self._adapt_workspace()

    def _add_settings_page(self, section):
        page = QWidget()
        layout = QVBoxLayout(page)
        layout.setContentsMargins(9, 9, 12, 9)
        layout.setSpacing(16)
        layout.addWidget(section)
        layout.addStretch()
        self.settings_pages.addWidget(page)

    def _select_settings_page(self, index):
        if 0 <= index < self.settings_pages.count():
            self.settings_pages.setCurrentIndex(index)
            self.settings_nav_buttons[index].setChecked(True)
            self.page_selector.setCurrentIndex(index)
            self.settings_scroll.verticalScrollBar().setValue(0)

    def _connect_signals(self):
        self.save_button.clicked.connect(lambda: self._save_configuration(show_message=True))
        self.calibrate_button.clicked.connect(lambda: self._start_process("calibration"))
        self.start_button.clicked.connect(lambda: self._start_process("match"))
        self.stop_button.clicked.connect(self._stop_process)
        self.refresh_ports_button.clicked.connect(lambda: self._refresh_serial_ports())
        self.browse_video_button.clicked.connect(self._browse_test_video)
        self.browse_recording_button.clicked.connect(self._browse_recording_directory)
        self.refresh_presets_button.clicked.connect(self._refresh_calibration_presets)
        self.red_side.toggled.connect(
            lambda checked: self._refresh_calibration_presets() if checked else None
        )
        self.blue_side.toggled.connect(
            lambda checked: self._refresh_calibration_presets() if checked else None
        )
        self.red_side.toggled.connect(
            lambda checked: self._update_calibration_strategy_fields() if checked else None
        )
        self.blue_side.toggled.connect(
            lambda checked: self._update_calibration_strategy_fields() if checked else None
        )
        self.points_per_layer.valueChanged.connect(self._refresh_calibration_presets)
        self.calibration_strategy.currentIndexChanged.connect(
            self._update_calibration_strategy_fields
        )
        self.camera_mode.currentIndexChanged.connect(self._update_mode_fields)
        self.algorithm_mode.currentIndexChanged.connect(self._update_algorithm_fields)
        self.referee_mode.currentIndexChanged.connect(self._update_serial_fields)
        self.refresh_rx_devices_button.clicked.connect(self._refresh_rx_devices)
        self.apply_rx_devices_button.clicked.connect(self._apply_rx_devices)
        self.rx1_device.currentIndexChanged.connect(self._update_rx_apply_state)
        self.rx2_device.currentIndexChanged.connect(self._update_rx_apply_state)
        self.rx3_device.currentIndexChanged.connect(self._update_rx_apply_state)
        self.rx3_enabled.toggled.connect(self._update_rx_apply_state)

    def _load_settings(self):
        global_config = self.config.get("global", {})
        state = global_config.get("state", "B")
        self.red_side.setChecked(state == "R")
        self.blue_side.setChecked(state != "R")
        self._select_combo_data(self.camera_mode, global_config.get("camera_mode", "test"))
        self._select_combo_data(
            self.algorithm_mode,
            self.config.get("algorithm", {}).get("mode", "legacy"),
        )
        self.multi_car.setChecked(bool(global_config.get("multi_car_recognition", True)))
        recording_config = self.config.get("recording", {})
        self.record_video_checkbox.setChecked(
            bool(recording_config.get("enabled", global_config.get("save_img", False)))
        )
        self._initialize_recording_path()
        self.blind_zone.setChecked(bool(self.config.get("blind_zone", {}).get("enabled", True)))
        if self.config.get('_map_profile'):
            self.blind_zone.setEnabled(False)
            self.blind_zone.setToolTip('2027 真实相机盲区尚未标定，旧赛季固定预测点已在运行时停用。')
        configured_transport = self.config.get("referee", {}).get("transport")
        if configured_transport not in ("radio_ros", "legacy_serial"):
            configured_transport = "legacy_serial" if global_config.get("use_serial", False) else "radio_ros"
        self._select_combo_data(self.referee_mode, configured_transport)

        filter_type = self.config.get("filter", {}).get("type", "sliding_window")
        if filter_type == "hybrid":
            filter_type = "hybrid_gated_kalman"
        self._select_combo_data(self.filter_type, filter_type)
        self._select_combo_data(
            self.vulnerability_mode,
            "disabled",
        )

        serial_config = self.config.get("serial", {})
        self._refresh_serial_ports(serial_config.get("port", "/dev/ttyUSB0"))
        camera_config = self.config.get("camera_params", {})
        self.camera_serial.setText(str(camera_config.get("device_serial", "") or ""))
        self.exposure.setValue(float(camera_config.get("exposure_time", 16000.0)))
        self.gain.setValue(float(camera_config.get("gain", 0.0)))
        self._populate_rx_device_boxes([], self._configured_rx_uris())

        calibration_config = self.config.get("calibration", {})
        self._select_combo_data(
            self.calibration_strategy,
            calibration_config.get("strategy", "two_layer_mask"),
        )
        self.points_per_layer.setValue(int(calibration_config.get("points_per_layer", 4)))
        self.run_after_save.setChecked(bool(calibration_config.get("run_after_save", True)))
        pnp_config = calibration_config.get("pnp", {})
        self.pnp_pairs_path.setText(str(pnp_config.get(
            "pairs_path", "tool/data/map2027/step-landmarks-v1.json")))
        self.pnp_intrinsics_session.setText(str(pnp_config.get(
            "intrinsics_session", "tool/data/intrinsics/20261119T092303Z-c2e877ea")))
        self.pnp_pose_path.setText(str(pnp_config.get(
            "pose_path", "tool/data/map2027/pnp-pose-{side}.json")))
        self.pnp_allow_intrinsics_resize.setChecked(bool(
            pnp_config.get("allow_intrinsics_resize", True)))
        self.pnp_allow_test_fallback.setChecked(bool(
            pnp_config.get("allow_test_fallback", True)))
        self.pnp_undistorted_pixels.setChecked(bool(
            pnp_config.get("undistorted_pixels", False)))
        self.pnp_raycast.setChecked(bool(pnp_config.get("raycast", True)))
        self._refresh_calibration_presets()
        self._update_calibration_strategy_fields()
        test_config = global_config.get("test", {})
        self.test_video.setText(str(test_config.get("video_path", "") or ""))
        self._update_mode_fields()
        self._update_algorithm_fields()
        self._update_serial_fields()

    @staticmethod
    def _select_combo_data(combo, value):
        index = combo.findData(value)
        if index >= 0:
            combo.setCurrentIndex(index)

    def _refresh_serial_ports(self, preferred_port=None):
        current = preferred_port if preferred_port is not None else self.serial_port.currentText().strip()
        ports = sorted(list_ports.comports(), key=lambda item: item.device)
        self.serial_devices = {item.device for item in ports}
        self.serial_port.blockSignals(True)
        self.serial_port.clear()
        for item in ports:
            label = item.device
            if item.description and item.description != "n/a":
                label += f" · {item.description}"
            self.serial_port.addItem(label, item.device)
        if current and current not in self.serial_devices:
            self.serial_port.addItem(current, current)
        target_index = self.serial_port.findData(current)
        if target_index >= 0:
            self.serial_port.setCurrentIndex(target_index)
        elif self.serial_port.count() > 0:
            self.serial_port.setCurrentIndex(0)
        else:
            self.serial_port.setEditText(current or "/dev/ttyUSB0")
        self.serial_port.blockSignals(False)
        self._poll_status()

    def _configured_rx_uris(self):
        try:
            radio_config = load_config(RADIO_CONFIG_PATH).get("radio", {})
        except Exception as error:
            self._append_log(f"读取无线电设备配置失败: {error}")
            radio_config = {}
        return {
            "rx1": str(radio_config.get("rx1_uri", "")).strip(),
            "rx2": str(radio_config.get("rx2_uri", "")).strip(),
            "rx3": str(radio_config.get("rx3_uri", "")).strip(),
            "rx3_enabled": bool(radio_config.get("rx3_enabled", False)),
        }

    def _populate_rx_device_boxes(self, devices, configured_uris):
        self.rx3_enabled.blockSignals(True)
        self.rx3_enabled.setChecked(configured_uris.get("rx3_enabled", False))
        self.rx3_enabled.blockSignals(False)
        for combo, role in (
            (self.rx1_device, "rx1"),
            (self.rx2_device, "rx2"),
            (self.rx3_device, "rx3"),
        ):
            configured_uri = configured_uris.get(role, "")
            combo.blockSignals(True)
            combo.clear()
            selected_index = -1
            if role == "rx3":
                combo.addItem("不启用 RX3", "")
                combo.setItemData(0, True, Qt.UserRole + 1)
                selected_index = 0 if not configured_uri else -1
            for device in devices:
                uri = str(device.get("uri", "")).strip()
                if not uri:
                    continue
                index = combo.count()
                combo.addItem(str(device.get("label", uri)), uri)
                combo.setItemData(index, device.get("available", True) is True, Qt.UserRole + 1)
                if uri == configured_uri:
                    selected_index = index
            if configured_uri and selected_index < 0:
                selected_index = combo.count()
                combo.addItem(f"{configured_uri}（当前配置，未检测到）", configured_uri)
                combo.setItemData(selected_index, False, Qt.UserRole + 1)
            if selected_index >= 0:
                combo.setCurrentIndex(selected_index)
            combo.blockSignals(False)
        self._update_rx_apply_state()

    def _refresh_rx_devices(self):
        if self.radio_scan_process is not None:
            return
        configured = self._configured_rx_uris()
        process = QProcess(self)
        process.setProcessChannelMode(QProcess.SeparateChannels)
        process.finished.connect(self._rx_device_scan_finished)
        process.errorOccurred.connect(self._rx_device_scan_error)
        self.radio_scan_process = process
        self.refresh_rx_devices_button.setEnabled(False)
        self.rx_device_status.setText("正在扫描 PlutoSDR 和 RTL-SDR；扫描期间启动台仍可操作。")
        self._append_log("正在扫描 IIO/PlutoSDR 与 Soapy/RTL-SDR 设备…")
        arguments = [str(RADIO_DEVICE_DISCOVERY_SCRIPT)]
        for uri in (configured.get("rx1", ""), configured.get("rx2", ""), configured.get("rx3", "")):
            if uri:
                arguments.extend(("--current-uri", uri))
        environment = QProcessEnvironment.systemEnvironment()
        try:
            radio_config = load_config(RADIO_CONFIG_PATH).get("radio", {})
            rtl_library_dir = str(radio_config.get("rtl_driver_library_dir", "") or "").strip()
        except Exception:
            rtl_library_dir = ""
        if rtl_library_dir:
            arguments.extend(("--rtl-library-dir", str(Path(rtl_library_dir).expanduser())))
            library_path = str(Path(rtl_library_dir).expanduser())
            inherited_library_path = environment.value("LD_LIBRARY_PATH", "")
            if library_path not in inherited_library_path.split(os.pathsep):
                environment.insert(
                    "LD_LIBRARY_PATH",
                    f"{library_path}{os.pathsep}{inherited_library_path}" if inherited_library_path else library_path,
                )
        process.setProcessEnvironment(environment)
        process.start(sys.executable, arguments)
        self.radio_scan_timeout.start(20000)

    def _stop_rx_device_scan_if_needed(self):
        if self.radio_scan_process is not None and self.radio_scan_process.state() != QProcess.NotRunning:
            self.radio_scan_process.kill()
            self.rx_device_status.setText("设备扫描超时；请检查 iio_info / SoapySDRUtil 是否可用后重试。")

    def _rx_device_scan_finished(self, exit_code, _exit_status):
        process = self.radio_scan_process
        self.radio_scan_process = None
        self.radio_scan_timeout.stop()
        self.refresh_rx_devices_button.setEnabled(True)
        raw = bytes(process.readAllStandardOutput()).decode("utf-8", errors="replace") if process else ""
        stderr = bytes(process.readAllStandardError()).decode("utf-8", errors="replace") if process else ""
        if process is not None:
            process.deleteLater()
        try:
            result = json.loads(raw)
            devices = result.get("devices", [])
            warnings = result.get("warnings", [])
        except (json.JSONDecodeError, AttributeError) as error:
            self.rx_device_status.setText("扫描结果无法读取，请查看启动台日志。")
            self._append_log(f"无线电设备扫描结果无效: {error}; {stderr.strip()}")
            return
        configured = self._configured_rx_uris()
        self._populate_rx_device_boxes(devices, configured)
        if exit_code != 0:
            self._append_log(f"无线电设备扫描程序退出码={exit_code}; {stderr.strip()}")
        for warning in warnings:
            self._append_log(f"设备扫描提示: {warning}")
        available_count = sum(device.get("available", True) is True for device in devices)
        inaccessible_plutos = sum(
            device.get("kind") == "pluto" and device.get("available") is False
            for device in devices
        )
        if available_count:
            self.rx_device_status.setText(
                f"发现 {available_count} 台可用接收设备。启用的 RX1/RX2/RX3 必须选择不同设备；"
                "RTL-SDR 需已安装匹配的 Soapy 驱动。"
                + (
                    f"另有 {inaccessible_plutos} 台 Pluto 已通过 USB 识别，但 IIO 无法打开；"
                    "请检查主机 USB 权限后刷新。"
                    if inaccessible_plutos else ""
                )
            )
            self._append_log(
                f"无线电设备扫描完成：IIO 可用 {available_count} 台，"
                f"USB 识别但不可用 {inaccessible_plutos} 台 Pluto"
            )
        elif devices:
            self.rx_device_status.setText(
                f"USB 已发现 {inaccessible_plutos} 台 Pluto，但当前用户无法通过 IIO 打开；"
                "请检查主机 USB 权限后重新插拔并刷新。"
            )
            self._append_log(
                f"无线电设备扫描完成：物理识别 {inaccessible_plutos} 台 Pluto，IIO 均不可用"
            )
        else:
            self.rx_device_status.setText(
                "未发现可用设备。当前配置保留在下拉框中但不能应用；确认 Pluto 网络/IIO 与 RTL Soapy 驱动后刷新。"
            )
            self._append_log("无线电设备扫描完成：未发现可用设备")

    def _rx_device_scan_error(self, error):
        if self.radio_scan_process is None:
            return
        if error == QProcess.FailedToStart:
            process = self.radio_scan_process
            self.radio_scan_process = None
            self.radio_scan_timeout.stop()
            self.refresh_rx_devices_button.setEnabled(True)
            self.rx_device_status.setText("无法启动设备扫描程序。")
            self._append_log(f"无法启动无线电设备扫描: {process.errorString()}")
            process.deleteLater()

    def _selected_rx_devices(self):
        return (
            (self.rx1_device.currentData(), self.rx1_device.currentData(Qt.UserRole + 1) is True),
            (self.rx2_device.currentData(), self.rx2_device.currentData(Qt.UserRole + 1) is True),
            (self.rx3_device.currentData(), self.rx3_device.currentData(Qt.UserRole + 1) is True),
        )

    def _update_rx_apply_state(self, *_args):
        if not hasattr(self, "apply_rx_devices_button"):
            return
        (rx1_uri, rx1_available), (rx2_uri, rx2_available), (rx3_uri, rx3_available) = self._selected_rx_devices()
        rx3_valid = not self.rx3_enabled.isChecked() or bool(rx3_available and rx3_uri)
        active_uris = [rx1_uri, rx2_uri] + ([rx3_uri] if self.rx3_enabled.isChecked() else [])
        self.apply_rx_devices_button.setEnabled(
            bool(rx1_available and rx2_available and rx1_uri and rx2_uri and rx3_valid and len(set(active_uris)) == len(active_uris))
        )

    def _apply_rx_devices(self):
        (rx1_uri, rx1_available), (rx2_uri, rx2_available), (rx3_uri, rx3_available) = self._selected_rx_devices()
        rx3_enabled = self.rx3_enabled.isChecked()
        if not rx1_available or not rx2_available:
            QMessageBox.warning(self, "设备尚未确认", "请先刷新设备，并为 RX1、RX2 各选择一台已检测到的设备。")
            return
        active_uris = [rx1_uri, rx2_uri] + ([rx3_uri] if rx3_enabled else [])
        if rx3_enabled and not rx3_available:
            QMessageBox.warning(self, "设备尚未确认", "启用 RX3 时，请先刷新并选择一台已检测到的第三台 SDR。")
            return
        if len(set(active_uris)) != len(active_uris):
            QMessageBox.warning(self, "设备重复", "已启用的 RX1、RX2、RX3 必须分别使用不同 SDR。")
            return

        try:
            radio_config = load_config(RADIO_CONFIG_PATH).get("radio", {})
            rtl_library_dir = str(radio_config.get("rtl_driver_library_dir", "") or "").strip()
        except Exception as error:
            QMessageBox.critical(self, "无线电配置读取失败", str(error))
            return
        if rtl_library_dir and any(str(uri).startswith("rtlsdr:") for uri in active_uris):
            driver_path = Path(rtl_library_dir).expanduser() / "librtlsdr.so.0"
            if not driver_path.is_file():
                QMessageBox.warning(
                    self,
                    "RTL-SDR 驱动未就绪",
                    f"配置的 RTL-SDR 驱动文件不存在：\n{driver_path}\n请先修复驱动路径，再应用设备。",
                )
                return

        try:
            update_config_values(RADIO_CONFIG_PATH, {
                "radio.rx1_uri": str(rx1_uri),
                "radio.rx2_uri": str(rx2_uri),
                "radio.rx3_uri": str(rx3_uri or ""),
                "radio.rx3_enabled": rx3_enabled,
            })
        except Exception as error:
            QMessageBox.critical(self, "无线电配置保存失败", str(error))
            self._append_log(f"无线电设备配置保存失败: {error}")
            return

        dashboard_port = 8765
        try:
            app_config = load_config(RADIO_CONFIG_PATH).get("app", {})
            dashboard_port = int(app_config.get("port", dashboard_port))
        except Exception:
            pass
        payload = json.dumps({
            "sdr_uris": {"rx1": str(rx1_uri), "rx2": str(rx2_uri), "rx3": str(rx3_uri or "")},
            "rx3_enabled": rx3_enabled,
            "persist": True,
        }).encode("utf-8")
        dashboard_synced = False
        try:
            request = Request(
                f"http://127.0.0.1:{dashboard_port}/api/config",
                data=payload,
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urlopen(request, timeout=1.5) as response:
                dashboard_synced = response.status == 200
        except (OSError, URLError, TimeoutError):
            pass

        request_path = Path(os.environ.get(
            "RM_RADIO_DEVICE_SELECTION_REQUEST",
            f"/tmp/shark-radio-device-selection-{os.environ.get('SUDO_UID', os.getuid())}.request",
        ))
        try:
            request_path.parent.mkdir(parents=True, exist_ok=True)
            temporary_path = request_path.with_name(f".{request_path.name}.{os.getpid()}.tmp")
            with temporary_path.open("w", encoding="utf-8") as request_file:
                request_file.write(f"{rx1_uri}\n{rx2_uri}\n{rx3_uri if rx3_enabled else ''}\n")
                request_file.flush()
                os.fsync(request_file.fileno())
            os.chmod(temporary_path, 0o600)
            os.replace(temporary_path, request_path)
        except OSError as error:
            QMessageBox.critical(self, "无法应用无线电设备", f"设备配置已保存，但无法提交 RX 重启请求：\n{error}")
            self._append_log(f"RX 重启请求写入失败: {error}")
            return

        self._append_log(
            f"已保存 RX1={rx1_uri}、RX2={rx2_uri}、RX3={rx3_uri if rx3_enabled else '关闭'}，正在请求无线电管理脚本重启接收链路。"
        )
        if dashboard_synced:
            self.rx_device_status.setText(
                "配置已保存并提交 RX 切换请求。接收链路会短暂中断，裁判通信和 Dashboard 保持运行。"
            )
        else:
            self.rx_device_status.setText(
                "配置与重启请求已保存；未连接 Dashboard。无线电管理脚本运行时会切换 RX，否则下次启动将读取新配置。"
            )

    def _selected_serial_port(self):
        return self.serial_port.currentText().split(" · ", 1)[0].strip()

    def _refresh_calibration_presets(self):
        selected_name = self.calibration_preset.currentData()
        side = "R" if self.red_side.isChecked() else "B"
        binding = map_binding(self.config, side)
        point_count = self.points_per_layer.value()
        self.calibration_preset.blockSignals(True)
        self.calibration_preset.clear()
        self.calibration_preset.addItem("不使用地图预制", "")
        try:
            presets = list_presets(
                self.config.get('calibration', {}).get('presets_path', DEFAULT_PRESET_PATH),
                side=side,
                points_per_layer=point_count,
                map_binding=binding,
            )
        except CalibrationPresetError as error:
            self.calibration_preset.setToolTip(str(error))
            self.calibration_preset.blockSignals(False)
            if hasattr(self, "log_output"):
                self._append_log(f"地图预制方案读取失败: {error}")
            return

        for preset in presets:
            self.calibration_preset.addItem(preset["name"], preset["name"])
        if binding and not selected_name:
            selected_name = default_preset_name(side)
        selected_index = self.calibration_preset.findData(selected_name)
        if binding and selected_index < 0:
            selected_index = self.calibration_preset.findData(default_preset_name(side))
        self.calibration_preset.setCurrentIndex(max(0, selected_index))
        own_name = "红方" if side == "R" else "蓝方"
        self.calibration_preset.setToolTip(
            f"仅显示己方{own_name}、每层 {point_count} 点的地图方案；"
            "视频/相机图像点仍需手动标定，方案可在标定窗口的“地图预制”菜单中管理"
        )
        self.calibration_preset.blockSignals(False)
        if binding:
            try:
                validate_map_calibration(self.config['paths']['calibration']['red' if side == 'R' else 'blue'], binding)
                detail = '已有配套矩阵；仍需现场精度验收'
            except ValueError:
                detail = '待采集相机对应点／新矩阵'
            self.map_profile_status.setText(f'2027 V1.0.0 · {"红方" if side == "R" else "蓝方"} · {detail}')
        else:
            self.map_profile_status.setText('旧赛季配置（2027 地图档案未启用）')

    def _update_calibration_strategy_fields(self, *_):
        strategy = str(self.calibration_strategy.currentData() or "two_layer_mask")
        two_layer_enabled = strategy == "two_layer_mask"
        pnp_enabled = strategy == "pnp_3d"
        side = "R" if self.red_side.isChecked() else "B"
        side_name = "红方" if side == "R" else "蓝方"
        map_profile_enabled = bool(self.config.get("_map_profile"))
        self.calibration_preset.setEnabled(two_layer_enabled)
        self.refresh_presets_button.setEnabled(two_layer_enabled)
        self.points_per_layer.setEnabled(two_layer_enabled and not map_profile_enabled)
        self.run_after_save.setEnabled(two_layer_enabled)
        for control in (
            self.pnp_pairs_path, self.pnp_pairs_browse,
            self.pnp_intrinsics_session, self.pnp_intrinsics_browse,
            self.pnp_pose_path, self.pnp_pose_browse,
            self.pnp_allow_intrinsics_resize, self.pnp_allow_test_fallback,
            self.pnp_undistorted_pixels, self.pnp_raycast,
        ):
            control.setEnabled(pnp_enabled)
        for label, field in self.pnp_form_rows:
            if label is not None:
                label.setVisible(pnp_enabled)
            field.setVisible(pnp_enabled)
        if two_layer_enabled:
            self.calibration_strategy_status.setText(
                "双层掩码不读取 PnP 位姿文件；使用己方地图档案的两层矩阵进行投影。"
            )
        else:
            try:
                pose_path = self._pnp_match_pose_path(side)
            except (IndexError, KeyError, ValueError) as error:
                self.calibration_strategy_status.setText(f"三维 PnP 比赛路径无效：{error}")
                return
            pose_status = "比赛所需位姿文件已存在" if pose_path.is_file() else "比赛所需位姿文件尚未生成"
            self.calibration_strategy_status.setText(
                f"三维 PnP：标定需地标配对 JSON 和内参会话，并生成 {side_name} 位姿；"
                f"比赛需 {side_name} 位姿文件（{pose_status}：{pose_path}）。"
                "可选加载完整 3D 网格做像素首交。"
                "旧赛季照片、缩放内参或全点回退生成的位姿仅允许在测试图像/测试视频中运行，"
                "不能用于现场精度验收。"
            )

    def _update_mode_fields(self):
        mode = self.camera_mode.currentData()
        mindvision = mode == "mindvision"
        hik = mode == "hik"
        self.camera_serial.setEnabled(mode == "hik")
        self.camera_serial_label.setText("相机序列号（仅海康）")
        self.camera_serial.setPlaceholderText(
            "留空则使用第一台海康相机" if hik else "当前模式不使用海康序列号"
        )
        self.exposure.setEnabled(hik or mindvision)
        if mindvision:
            self.exposure.setRange(4.0, 32400.0)
            self.exposure.setToolTip("迈德威视曝光时间，范围 4～32400 μs")
        else:
            self.exposure.setRange(10.0, 1000000.0)
            self.exposure.setToolTip("海康相机曝光时间，单位 μs")
        self.gain.setEnabled(hik)
        self.gain.setToolTip(
            "海康相机增益，单位 dB。迈德威视增益由设备默认值控制，不直接映射该数值。"
            if mindvision else "海康相机增益，单位 dB"
        )
        self.test_video.setEnabled(mode == "test")
        self.browse_video_button.setEnabled(mode == "test")

    def _update_serial_fields(self):
        enabled = self.referee_mode.currentData() == "legacy_serial"
        self.serial_port.setEnabled(enabled)
        self.refresh_ports_button.setEnabled(enabled)
        self.serial_port_row.setVisible(enabled)
        self.serial_port_label.setVisible(enabled)
        self._poll_status()

    def _update_algorithm_fields(self):
        legacy = self.algorithm_mode.currentData() == "legacy"
        self.multi_car.setEnabled(legacy)
        self.filter_type.setEnabled(legacy)
        if legacy:
            self.multi_car.setToolTip("")
            self.filter_type.setToolTip("")
        else:
            hint = "新算法始终按车辆轨迹批量处理，并使用独立的真实 dt 卡尔曼滤波"
            self.multi_car.setToolTip(hint)
            self.filter_type.setToolTip(hint)

    def _browse_test_video(self):
        filename, _ = QFileDialog.getOpenFileName(
            self,
            "选择测试视频",
            str(PROJECT_ROOT / "raw"),
            "视频文件 (*.mp4 *.avi *.mkv *.mov);;所有文件 (*)",
        )
        if not filename:
            return
        selected = Path(filename)
        try:
            selected = selected.relative_to(PROJECT_ROOT)
        except ValueError:
            pass
        self.test_video.setText(str(selected))

    def _configured_default_recording_root(self):
        configured = self.config.get("recording", {}).get("default_root", "save_img")
        default_root = Path(str(configured)).expanduser()
        if not default_root.is_absolute():
            default_root = PROJECT_ROOT / default_root
        return default_root.resolve()

    def _initialize_recording_path(self):
        recording_config = self.config.get("recording", {})
        default_root = self._configured_default_recording_root()
        try:
            storage = suggest_recording_storage(
                default_root,
                prefer_external=True,
                external_directory=recording_config.get(
                    "external_directory", "SHARK-radar-recordings"
                ),
            )
        except Exception as error:
            storage = suggest_recording_storage(default_root, prefer_external=False)
            self._append_log(f"外接硬盘扫描失败，已使用默认录像目录: {error}")

        self.recording_path.setText(str(storage.root))
        if storage.is_external:
            self.recording_path.setToolTip(
                f"已检测到外接硬盘 {storage.mount_point}；"
                "每场录像会保存到此目录下带统一 match_run_id 的子目录"
            )
            self._append_log(f"录像目录已初始化为外接硬盘: {storage.root}")
        else:
            self.recording_path.setToolTip(
                "未检测到可写外接硬盘，当前为默认目录；"
                "每场录像会保存到此目录下带统一 match_run_id 的子目录"
            )
            self._append_log(f"未检测到可写外接硬盘，录像目录使用默认路径: {storage.root}")

    def _normalized_recording_path(self):
        text = self.recording_path.text().strip()
        if not text:
            return None
        selected = Path(text).expanduser()
        if not selected.is_absolute():
            selected = PROJECT_ROOT / selected
        return selected.resolve()

    @staticmethod
    def _absolute_repo_path(value):
        selected = Path(str(value).strip()).expanduser()
        return selected.resolve() if selected.is_absolute() else (REPO_ROOT / selected).resolve()

    def _pnp_match_pose_path(self, side):
        simulated = simulation_pose_path("pnp_3d", self.config["global"].get("test"))
        return simulated or self._pnp_pose_path_for_side(side)

    def _pnp_pose_path_for_side(self, side):
        template = self.pnp_pose_path.text().strip() or "tool/data/map2027/pnp-pose-{side}.json"
        return self._absolute_repo_path(template.format(side=side))

    @staticmethod
    def _make_path_row(line_edit, browse_button):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(10)
        layout.addWidget(line_edit, 1)
        layout.addWidget(browse_button)
        return row

    def _browse_pnp_pairs(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "选择地标配对 JSON", str(self._absolute_repo_path(self.pnp_pairs_path.text())),
            "JSON 文件 (*.json)")
        if path:
            self.pnp_pairs_path.setText(str(Path(path).resolve()))

    def _browse_pnp_intrinsics(self):
        path = QFileDialog.getExistingDirectory(
            self, "选择内参采集目录", str(self._absolute_repo_path(self.pnp_intrinsics_session.text())),
            QFileDialog.ShowDirsOnly)
        if path:
            self.pnp_intrinsics_session.setText(str(Path(path).resolve()))

    def _browse_pnp_pose(self):
        path, _ = QFileDialog.getSaveFileName(
            self, "PnP 位姿输出文件", str(self._absolute_repo_path(self.pnp_pose_path.text())),
            "JSON 文件 (*.json)")
        if path:
            self.pnp_pose_path.setText(str(Path(path).resolve()))

    def _browse_recording_directory(self):
        initial = self._normalized_recording_path() or self._configured_default_recording_root()
        directory = QFileDialog.getExistingDirectory(
            self,
            "选择录像存储目录",
            str(initial),
            QFileDialog.ShowDirsOnly,
        )
        if directory:
            self.recording_path.setText(str(Path(directory).resolve()))
            self.recording_path.setToolTip(
                "操作者选择的录像目录；每场录像会保存到其下带统一 match_run_id 的子目录"
            )

    def _save_configuration(self, show_message=False):
        port = self._selected_serial_port()
        mode = str(self.referee_mode.currentData())
        if mode == "legacy_serial" and not port:
            QMessageBox.warning(self, "配置未保存", "启用裁判系统时必须填写串口端口。")
            return False

        recording_path = self._normalized_recording_path()
        if recording_path is None:
            QMessageBox.warning(self, "配置未保存", "请选择录像存储目录。")
            return False
        if recording_path.exists() and not recording_path.is_dir():
            QMessageBox.warning(
                self,
                "配置未保存",
                f"录像存储路径不是目录：\n{recording_path}",
            )
            return False

        updates = {
            "global.state": "R" if self.red_side.isChecked() else "B",
            "global.camera_mode": str(self.camera_mode.currentData()),
            "algorithm.mode": str(self.algorithm_mode.currentData()),
            "global.multi_car_recognition": self.multi_car.isChecked(),
            "global.use_serial": mode == "legacy_serial",
            "referee.transport": mode,
            "recording.selected_root": str(recording_path),
            "global.test.video_path": self.test_video.text().strip(),
            "blind_zone.enabled": self.blind_zone.isChecked(),
            "double_vulnerability.enabled": False,
            "double_vulnerability.trigger_mode": str(self.vulnerability_mode.currentData()),
            "calibration.strategy": str(self.calibration_strategy.currentData()),
            "calibration.points_per_layer": self.points_per_layer.value(),
            "calibration.run_after_save": self.run_after_save.isChecked(),
            "serial.port": port or "/dev/ttyUSB0",
            "filter.type": str(self.filter_type.currentData()),
            "camera_params.exposure_time": float(self.exposure.value()),
            "camera_params.gain": float(self.gain.value()),
            "camera_params.device_serial": self.camera_serial.text().strip(),
        }
        if "enabled" in self.config.get("recording", {}):
            updates["recording.enabled"] = self.record_video_checkbox.isChecked()
        else:
            # 兼容尚未迁移到 recording.enabled 的旧版现场配置。
            updates["global.save_img"] = self.record_video_checkbox.isChecked()
        if updates["calibration.strategy"] == "pnp_3d":
            updates.update({
                "calibration.pnp.pairs_path": self.pnp_pairs_path.text().strip(),
                "calibration.pnp.intrinsics_session": self.pnp_intrinsics_session.text().strip(),
                "calibration.pnp.pose_path": self.pnp_pose_path.text().strip(),
                "calibration.pnp.allow_intrinsics_resize": self.pnp_allow_intrinsics_resize.isChecked(),
                "calibration.pnp.allow_test_fallback": self.pnp_allow_test_fallback.isChecked(),
                "calibration.pnp.undistorted_pixels": self.pnp_undistorted_pixels.isChecked(),
                "calibration.pnp.raycast": self.pnp_raycast.isChecked(),
            })
        try:
            if self.config.get('_map_profile'):
                updates.pop('blind_zone.enabled', None)
            self.config = apply_map_runtime(update_config_values(CONFIG_PATH, updates))
        except Exception as error:
            self._append_log(f"配置保存失败: {error}")
            QMessageBox.critical(self, "配置保存失败", str(error))
            return False

        side_name = "红方" if updates["global.state"] == "R" else "蓝方"
        communication_name = "无线电 ROS2" if mode == "radio_ros" else f"视觉串口 {port}"
        self._append_log(
            f"配置已保存：己方{side_name}，输入={updates['global.camera_mode']}，"
            f"算法={updates['algorithm.mode']}，"
            f"录像={'开' if self.record_video_checkbox.isChecked() else '关'}，"
            f"录像目录={updates['recording.selected_root']}，"
            f"裁判通信={communication_name}"
        )
        if show_message:
            QMessageBox.information(self, "配置已保存", "比赛配置已写入 config.yaml。")
        self._poll_status()
        return True

    def _start_process(self, kind):
        if self._process_is_running():
            QMessageBox.warning(self, "程序正在运行", "请先停止当前标定或比赛程序。")
            return
        strategy = str(self.calibration_strategy.currentData() or "two_layer_mask")
        if strategy not in ("two_layer_mask", "pnp_3d"):
            QMessageBox.warning(self, "标定策略无效", f"未知标定策略：{strategy}")
            return
        side = 'R' if self.red_side.isChecked() else 'B'
        is_pnp_solver = strategy == "pnp_3d" and kind == "calibration"
        pose_path = None
        if kind != "preview" and strategy == "pnp_3d":
            try:
                pose_path = (self._pnp_pose_path_for_side(side) if is_pnp_solver
                             else self._pnp_match_pose_path(side))
            except (IndexError, KeyError, ValueError) as error:
                QMessageBox.warning(self, "PnP 位姿路径无效", str(error))
                return
        if kind == 'match' and strategy == "two_layer_mask":
            try:
                test = self.config['global'].get('test', {})
                fixed_image = isinstance(test, dict) and test.get('use_test_image', False)
                validate_map_calibration(
                    self.config['paths']['calibration']['red' if side == 'R' else 'blue'],
                    map_binding(self.config, side),
                    camera_mode='test' if fixed_image else self.camera_mode.currentData(),
                )
            except ValueError as error:
                self._append_log(str(error))
                QMessageBox.warning(self, '请先完成新地图标定', str(error))
                return
        if kind == "match" and strategy == "pnp_3d":
            if not pose_path.is_file():
                side_name = "红方" if side == "R" else "蓝方"
                QMessageBox.warning(
                    self,
                    "缺少 PnP 位姿文件",
                    f"三维定位比赛需要当前己方（{side_name}）的位姿文件：\n{pose_path}\n\n"
                    "请检查模拟位姿路径，或关闭 test_pnp 后标定生成正式位姿。",
                )
                return
        if kind != "preview" and not self._save_configuration(show_message=False):
            return

        clear_runtime_status()
        process_args = ["-u", "calibration.py" if kind == "calibration" else "main.py"]
        process_directory = PROJECT_ROOT
        if kind == "preview":
            process_args.append("--image-only")
            self._append_log("本次只调试识别，不定位、不发送、不录像。")
        if is_pnp_solver:
            pairs_path = self._absolute_repo_path(self.pnp_pairs_path.text())
            intrinsics_session = self._absolute_repo_path(self.pnp_intrinsics_session.text())
            output_path = str(pose_path)
            if not pairs_path.is_file():
                QMessageBox.warning(self, "无法求解 PnP", f"地标配对文件不存在：\n{pairs_path}")
                return
            if not (intrinsics_session / "session.json").is_file():
                QMessageBox.warning(self, "无法求解 PnP", f"内参采集目录缺少 session.json：\n{intrinsics_session}")
                return
            process_args = [
                "-u", "-m", "tool.pnp.solve_2027_landmarks",
                "--pairs", str(pairs_path),
                "--intrinsics-session", str(intrinsics_session),
                "--output", output_path,
                "--side", side,
            ]
            if self.pnp_allow_intrinsics_resize.isChecked():
                process_args.append("--allow-intrinsics-resize")
            if self.pnp_allow_test_fallback.isChecked():
                process_args.append("--allow-test-fallback")
            if self.pnp_undistorted_pixels.isChecked():
                process_args.append("--undistorted-pixels")
            if self.pnp_raycast.isChecked():
                process_args.append("--raycast")
            process_directory = REPO_ROOT
        self.process = QProcess(self)
        self.process_kind = kind
        self.process.setWorkingDirectory(str(process_directory))
        self.process.setProcessChannelMode(QProcess.MergedChannels)
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert("PYTHONUNBUFFERED", "1")
        if kind == "preview":
            environment.insert("YSU_PREVIEW_CAMERA", str(self.camera_mode.currentData()))
            environment.insert("YSU_PREVIEW_SIDE", side)
            environment.insert("YSU_PREVIEW_ALGORITHM", str(self.algorithm_mode.currentData()))
            environment.insert("YSU_PREVIEW_VIDEO", self.test_video.text().strip())
        if kind == "calibration" and not is_pnp_solver:
            preset_name = str(self.calibration_preset.currentData() or "").strip()
            if preset_name:
                environment.insert(PRESET_ENVIRONMENT_VARIABLE, preset_name)
        self.process.setProcessEnvironment(environment)
        self.process.readyReadStandardOutput.connect(self._read_process_output)
        self.process.started.connect(self._process_started)
        self.process.finished.connect(self._process_finished)
        self.process.errorOccurred.connect(self._process_error)
        self.process.start(sys.executable, process_args)
        self._set_action_state(True)
        action = "PnP 求解与网格首交验证" if is_pnp_solver else (
            self._process_label())
        self._append_log(f"正在启动{action}...")
        self._poll_status()

    def _process_label(self):
        return {"calibration": "标定程序", "preview": "无场地识别调试"}.get(
            self.process_kind, "比赛主程序")

    def _process_started(self):
        action = self._process_label()
        self._append_log(f"{action}已启动，PID={int(self.process.processId())}")

    def _read_process_output(self):
        if self.process is None:
            return
        output = bytes(self.process.readAllStandardOutput()).decode("utf-8", errors="replace")
        for line in output.rstrip().splitlines():
            self._append_log(line, include_time=False)

    def _process_finished(self, exit_code, exit_status):
        action = self._process_label()
        self._append_log(f"{action}已结束，退出码={exit_code}")
        clear_runtime_status()
        if self.process is not None:
            self.process.deleteLater()
        self.process = None
        self.process_kind = None
        self._set_action_state(False)
        self._refresh_calibration_presets()
        self._update_calibration_strategy_fields()
        self._poll_status()

    def _process_error(self, error):
        if self.process is not None:
            self._append_log(f"进程错误: {self.process.errorString()} ({int(error)})")
        if error == QProcess.FailedToStart:
            clear_runtime_status()
            failed_process = self.process
            self.process = None
            self.process_kind = None
            self._set_action_state(False)
            if failed_process is not None:
                failed_process.deleteLater()
            self._poll_status()

    def _stop_process(self):
        if not self._process_is_running():
            return
        self._append_log("正在停止当前程序...")
        self.process.terminate()
        QTimer.singleShot(5000, self._kill_process_if_needed)

    def _kill_process_if_needed(self):
        if self._process_is_running():
            self._append_log("程序未按时退出，执行强制停止")
            self.process.kill()

    def _set_action_state(self, running):
        self.settings_shell.setEnabled(not running)
        self.save_button.setEnabled(not running)
        self.calibrate_button.setEnabled(not running)
        self.preview_button.setEnabled(not running)
        self.start_button.setEnabled(not running)
        self.stop_button.setEnabled(running)

    def _process_is_running(self):
        return self.process is not None and self.process.state() != QProcess.NotRunning

    def _poll_status(self):
        running = self._process_is_running()
        status = read_runtime_status()
        expected_pid = int(self.process.processId()) if running and self.process is not None else None
        if status and expected_pid and status.get("process_id") not in (None, expected_pid):
            status = {}

        if running:
            if self.process_kind == "preview":
                self.program_status.set_status("识别调试 · 不发送", "warning")
            elif status.get("phase") == "running":
                self.program_status.set_status("比赛运行中", "good")
            elif self.process_kind == "calibration":
                self.program_status.set_status("标定进行中", "warning")
            else:
                self.program_status.set_status("主程序启动中", "blue")
        else:
            self.program_status.set_status("未运行", "neutral")

        mode_name = self.camera_mode.currentText()
        camera_error = status.get("camera_error")
        if camera_error and running:
            self.camera_status.set_status(f"相机错误 · {camera_error}", "bad")
        elif status.get("camera_ready") and running:
            camera_fps = status.get("camera_fps")
            processing_fps = status.get("processing_fps", status.get("fps"))
            if camera_fps is None:
                text = f"{mode_name} · 采集待测"
                if processing_fps is not None:
                    text += f" / 处理 {float(processing_fps):.1f} FPS"
                self.camera_status.set_status(text, "warning")
            else:
                camera_fps = max(float(camera_fps), 0.0)
                processing_fps = max(float(processing_fps or 0.0), 0.0)
                level = "good"
                if camera_fps < 5.0 or processing_fps < 5.0:
                    level = "bad"
                elif camera_fps < 10.0 or processing_fps < 10.0:
                    level = "warning"
                self.camera_status.set_status(
                    f"{mode_name} · 采集 {camera_fps:.1f} / 处理 {processing_fps:.1f} FPS",
                    level,
                )
        elif running:
            self.camera_status.set_status(f"{mode_name} · 等待画面", "warning")
        else:
            self.camera_status.set_status(f"{mode_name} · 待启动", "neutral")

        if running and self.process_kind == "preview":
            self.referee_status.set_status("调试 · 通信关闭", "neutral")
            return
        if self.referee_mode.currentData() == "radio_ros":
            if not running:
                self.referee_status.set_status("无线电 ROS2 · 待启动", "neutral")
                return
            communication = status.get("referee_communication") or {}
            referee_status = communication.get("referee_status") or {}
            if referee_status.get("frame_timed_out"):
                timeout = float(referee_status.get("frame_timeout_sec", REFEREE_FRESH_SECONDS))
                self.referee_status.set_status(f"裁判错误 · {timeout:g} 秒未收到有效帧", "bad")
                return
            communication_error = str(communication.get("last_error") or "").strip()
            if communication_error:
                self.referee_status.set_status(f"裁判错误 · {communication_error}", "bad")
                return
            if status.get("radio_ros_connected"):
                last_packet = status.get("last_referee_packet_at")
                if last_packet and time.time() - float(last_packet) <= REFEREE_FRESH_SECONDS:
                    self.referee_status.set_status("无线电 ROS2 · 裁判在线", "good")
                else:
                    started_at = status.get("started_at")
                    waiting_age = time.time() - float(started_at) if started_at else 0.0
                    if waiting_age >= REFEREE_FRESH_SECONDS:
                        self.referee_status.set_status("裁判错误 · 2 秒未收到有效帧", "bad")
                    else:
                        self.referee_status.set_status("无线电 ROS2 · 等待裁判数据", "warning")
            else:
                self.referee_status.set_status("无线电未运行 · 推理降级", "bad")
            return

        port = self._selected_serial_port()
        port_present = port in self.serial_devices or (port and Path(port).exists())
        if not running:
            if port_present:
                self.referee_status.set_status("串口设备已发现", "warning")
            else:
                self.referee_status.set_status("未发现串口设备", "bad")
            return

        if status and not status.get("serial_open", False):
            error_text = status.get("serial_error")
            self.referee_status.set_status("串口打开失败" if error_text else "串口未打开", "bad")
            return
        if not status:
            self.referee_status.set_status("等待主程序打开串口", "warning")
            return

        last_packet = status.get("last_referee_packet_at")
        if last_packet:
            age = max(0.0, time.time() - float(last_packet))
            if age <= REFEREE_FRESH_SECONDS:
                command = status.get("last_referee_command") or "有效数据"
                self.referee_status.set_status(f"已接入 · {command}", "good")
            else:
                self.referee_status.set_status(f"数据中断 {int(age)} 秒", "bad")
        else:
            started_at = status.get("started_at")
            waiting_age = time.time() - float(started_at) if started_at else 0.0
            if waiting_age >= REFEREE_FRESH_SECONDS:
                self.referee_status.set_status("裁判错误 · 2 秒未收到有效帧", "bad")
            else:
                self.referee_status.set_status("串口已打开 · 等待裁判数据", "warning")

    def _append_log(self, message, include_time=True):
        if not message:
            return
        prefix = datetime.now().strftime("[%H:%M:%S] ") if include_time else ""
        self.log_output.appendPlainText(prefix + message)

    def _update_clock(self):
        self.clock_label.setText(datetime.now().strftime("%Y-%m-%d  %H:%M:%S"))

    def closeEvent(self, event):
        if self._process_is_running():
            choice = QMessageBox.question(
                self,
                "程序仍在运行",
                "关闭启动台会停止当前标定或比赛程序，确定关闭吗？",
                QMessageBox.Yes | QMessageBox.No,
                QMessageBox.No,
            )
            if choice != QMessageBox.Yes:
                event.ignore()
                return
            self.process.kill()
            self.process.waitForFinished(1500)
        event.accept()


def _save_screenshot(window, output_path, app):
    app.processEvents()
    screenshot = window.grab()
    screenshot.save(str(output_path))
    app.quit()


def main():
    parser = argparse.ArgumentParser(description="比赛控制中心")
    parser.add_argument("--smoke-test", action="store_true", help="启动页面后立即退出")
    parser.add_argument("--screenshot", type=Path, help="保存页面截图后退出")
    parser.add_argument("--windowed", action="store_true", help="使用普通窗口而不是最大化")
    arguments = parser.parse_args()

    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps)
    app = QApplication(sys.argv[:1])
    app.setApplicationName("Match Control Center")
    window = MatchLauncher()
    if arguments.windowed or arguments.smoke_test or arguments.screenshot:
        window.show()
    else:
        window.showMaximized()

    if arguments.screenshot:
        QTimer.singleShot(600, lambda: _save_screenshot(window, arguments.screenshot, app))
    elif arguments.smoke_test:
        QTimer.singleShot(300, app.quit)
    return app.exec_()


if __name__ == "__main__":
    sys.exit(main())
