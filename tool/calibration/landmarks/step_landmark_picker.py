#!/usr/bin/env python3
"""Interactively collect 2027 CAD landmarks and optional image correspondences."""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

import numpy as np
from PyQt5.QtCore import QPointF, Qt, QTimer, pyqtSignal
from PyQt5.QtGui import QColor, QBrush, QImageReader, QPainter, QPen, QPixmap
from PyQt5.QtWidgets import (
    QApplication,
    QComboBox,
    QFileDialog,
    QGraphicsEllipseItem,
    QGraphicsLineItem,
    QGraphicsScene,
    QGraphicsSimpleTextItem,
    QGraphicsView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from vtkmodules.qt.QVTKRenderWindowInteractor import QVTKRenderWindowInteractor
from vtkmodules.util.numpy_support import numpy_to_vtk, numpy_to_vtkIdTypeArray
from vtkmodules.vtkCommonCore import vtkPoints
from vtkmodules.vtkCommonDataModel import vtkCellArray, vtkPolyData
from vtkmodules.vtkFiltersCore import vtkPolyDataNormals
from vtkmodules.vtkFiltersSources import vtkSphereSource
from vtkmodules.vtkInteractionStyle import vtkInteractorStyleTrackballCamera
import vtkmodules.vtkRenderingOpenGL2  # Register the OpenGL backend used by QVTK.
from vtkmodules.vtkRenderingCore import (
    vtkActor,
    vtkCellPicker,
    vtkPolyDataMapper,
    vtkRenderer,
)

from tool import ROOT
DEFAULT_MODEL = ROOT / "tool/data/map2027/radar-lite-v3/radar-review.glb"
DEFAULT_MODEL_MANIFEST = DEFAULT_MODEL.with_name("manifest.json")
CAD_DIR = ROOT / "vision/images-2027/cad-v1.0.0"


def sha256(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def component_id_from_path(path):
    match = re.match(r"^(\d+)_", path[-1])
    if not match:
        raise ValueError(f"GLB 节点没有稳定的 CAD 部件编号：{path[-1]}")
    return int(match.group(1))


def cad_mm_from_gltf_m(points):
    points = np.asarray(points, dtype=np.float64)
    # GLB vertices use glTF (X, Y, Z) = CAD (X, Z, -Y).
    # Convert back to CAD (X, Y, Z), matching the PLY exporter and PnP raycaster.
    return points[:, [0, 2, 1]] * np.array([1000.0, -1000.0, 1000.0])


class ImageView(QGraphicsView):
    image_clicked = pyqtSignal(QPointF)

    def __init__(self):
        self.scene = QGraphicsScene()
        super().__init__(self.scene)
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setBackgroundBrush(QColor("#1e2730"))
        self.setDragMode(QGraphicsView.ScrollHandDrag)
        self.setTransformationAnchor(QGraphicsView.AnchorUnderMouse)
        self.setMinimumSize(300, 250)
        self.image_item = None
        self.image_size = None
        self.point_items = {}
        self.auto_fit = True
        self.press_position = None

    def set_image(self, pixmap):
        self.scene.clear()
        self.point_items.clear()
        self.image_item = self.scene.addPixmap(pixmap)
        self.image_item.setZValue(0)
        self.image_size = (pixmap.width(), pixmap.height())
        self.scene.setSceneRect(0, 0, pixmap.width(), pixmap.height())
        self.auto_fit = True
        self.fit_image()

    def fit_image(self):
        if self.image_item is not None:
            self.fitInView(self.scene.sceneRect(), Qt.KeepAspectRatio)

    def add_marker(self, key, xy, color="#ffad33", label=""):
        self.remove_marker(key)
        if self.image_item is None:
            return
        x, y = xy
        size = 18
        pen = QPen(QColor(color), 2)
        pen.setCosmetic(True)
        marker = self.scene.addEllipse(x - size / 2, y - size / 2, size, size,
                                       pen, QBrush(QColor(0, 0, 0, 40)))
        marker.setZValue(2)
        line_h = self.scene.addLine(x - size, y, x + size, y, pen)
        line_v = self.scene.addLine(x, y - size, x, y + size, pen)
        line_h.setZValue(2)
        line_v.setZValue(2)
        items = [marker, line_h, line_v]
        if label:
            text = QGraphicsSimpleTextItem(label)
            text.setBrush(QColor(color))
            text.setPen(QPen(Qt.black, 0.4))
            text.setPos(x + 10, y - 22)
            text.setZValue(3)
            self.scene.addItem(text)
            items.append(text)
        self.point_items[key] = items

    def remove_marker(self, key):
        for item in self.point_items.pop(key, []):
            self.scene.removeItem(item)

    def mouseReleaseEvent(self, event):
        moved = (self.press_position is not None and
                 (event.pos() - self.press_position).manhattanLength() > 3)
        super().mouseReleaseEvent(event)
        self.press_position = None
        if event.button() != Qt.LeftButton or self.image_item is None or moved:
            return
        point = self.mapToScene(event.pos())
        if 0 <= point.x() < self.image_size[0] and 0 <= point.y() < self.image_size[1]:
            self.image_clicked.emit(point)

    def mousePressEvent(self, event):
        self.press_position = event.pos()
        super().mousePressEvent(event)

    def wheelEvent(self, event):
        if not event.angleDelta().y():
            return
        factor = 1.2 if event.angleDelta().y() > 0 else 1 / 1.2
        self.scale(factor, factor)


class LandmarkPicker(QMainWindow):
    def __init__(self, model_path, manifest_path, image_path=None):
        super().__init__()
        self.model_path = Path(model_path).resolve()
        self.manifest_path = Path(manifest_path).resolve()
        self.model_manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
        self.cad_manifest_path = CAD_DIR / "manifest.json"
        self.cad_manifest = json.loads(self.cad_manifest_path.read_text(encoding="utf-8"))
        model_record = self.model_manifest.get("files", {}).get(self.model_path.name)
        if model_record is None or sha256(self.model_path) != model_record.get("sha256"):
            raise ValueError("地标模型与版本清单中的 SHA-256 不匹配")
        self.points = []
        self.image_path = None
        self.image_sha256 = None
        self.pick_new_point = False
        self.pair_image_point = False
        self.actor_component = []
        self.selected_actor = None
        self.marker_actor = None
        self.setWindowTitle("2027 场地三维地标与图像配对")
        self.resize(1550, 920)
        self.setMinimumSize(900, 600)

        self.name_input = QLineEdit()
        self.role_box = QComboBox()
        self.role_box.addItem("拟合点", "fit")
        self.role_box.addItem("独立检查点", "check")
        self.image_role_box = QComboBox()
        self.image_role_box.addItem("未标记", "unverified")
        self.image_role_box.addItem("2026旧赛季演练", "2026_rehearsal")
        self.image_role_box.addItem("2027现场照片（待核验）", "2027_field_unverified")
        self.status = QLabel("Shift+左键拾取三维表面；选择地标后可为其配图像点。")
        self.status.setWordWrap(True)
        self.status.setStyleSheet("padding: 8px; background: #edf3f7; color: #243342;")

        controls = QVBoxLayout()
        controls.addWidget(QLabel("地标名称或可辨认特征"))
        self.name_input.setPlaceholderText("例如：高地坡脚尖角")
        controls.addWidget(self.name_input)
        controls.addWidget(QLabel("用途"))
        controls.addWidget(self.role_box)
        self.new_point_button = QPushButton("拾取新三维地标")
        self.new_point_button.clicked.connect(self.arm_new_point)
        controls.addWidget(self.new_point_button)
        self.pair_button = QPushButton("为选中地标配图像点")
        self.pair_button.setEnabled(False)
        self.pair_button.clicked.connect(self.arm_image_pair)
        controls.addWidget(self.pair_button)
        self.delete_button = QPushButton("删除选中地标")
        self.delete_button.clicked.connect(self.delete_selected)
        controls.addWidget(self.delete_button)
        self.open_image_button = QPushButton("打开场地照片…")
        self.open_image_button.clicked.connect(self.open_image)
        controls.addWidget(self.open_image_button)
        controls.addWidget(QLabel("照片来源标记"))
        controls.addWidget(self.image_role_box)
        self.clear_image_button = QPushButton("清除选中点的图像配对")
        self.clear_image_button.clicked.connect(self.clear_image_pair)
        controls.addWidget(self.clear_image_button)
        controls.addWidget(QLabel("地标清单"))
        self.table = QTableWidget(0, 5)
        self.table.setHorizontalHeaderLabels(["ID", "特征", "用途", "CAD XYZ (mm)", "图像 (px)"])
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(1, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(3, QHeaderView.Stretch)
        self.table.horizontalHeader().setSectionResizeMode(4, QHeaderView.ResizeToContents)
        self.table.setSelectionBehavior(QTableWidget.SelectRows)
        self.table.setSelectionMode(QTableWidget.SingleSelection)
        self.table.itemSelectionChanged.connect(self.selection_changed)
        controls.addWidget(self.table, 1)
        self.save_button = QPushButton("保存地标 JSON…")
        self.save_button.clicked.connect(self.save_points)
        controls.addWidget(self.save_button)
        controls.addWidget(self.status)
        help_text = QLabel(
            "模型坐标为 CAD XYZ 毫米。网格点击点受当前约 5 mm 几何离散影响，"
            "请记录具体特征并人工复核；不要将旧赛季照片配对结果用于 2027 PnP。"
        )
        help_text.setWordWrap(True)
        controls.addWidget(help_text)
        control_widget = QWidget()
        control_widget.setLayout(controls)
        control_widget.setMinimumWidth(320)

        self.vtk_widget = QVTKRenderWindowInteractor(self)
        self.vtk_widget.setMinimumSize(350, 250)
        self.renderer = vtkRenderer()
        self.renderer.SetBackground(0.08, 0.15, 0.21)
        self.vtk_widget.GetRenderWindow().AddRenderer(self.renderer)
        self.picker = vtkCellPicker()
        self.picker.SetTolerance(0.0008)
        self.load_model()
        interactor = self.vtk_widget.GetRenderWindow().GetInteractor()
        self.interactor_style = vtkInteractorStyleTrackballCamera()
        interactor.SetInteractorStyle(self.interactor_style)
        interactor.AddObserver("LeftButtonPressEvent", self.on_model_click, 1.0)
        self.vtk_interactor = interactor

        self.image_view = ImageView()
        self.image_view.image_clicked.connect(self.on_image_click)
        image_panel = QWidget()
        image_layout = QVBoxLayout()
        image_layout.setContentsMargins(4, 4, 4, 4)
        self.image_title = QLabel("场地照片：尚未载入")
        image_layout.addWidget(self.image_title)
        self.image_hint = QLabel("可加载旧赛季照片演练配对交互；不代表 2027 对应关系。")
        self.image_hint.setWordWrap(True)
        image_layout.addWidget(self.image_hint)
        image_layout.addWidget(self.image_view, 1)
        fit_button = QPushButton("适应照片窗口")
        fit_button.clicked.connect(self.image_view.fit_image)
        image_layout.addWidget(fit_button)
        image_panel.setLayout(image_layout)

        content = QSplitter(Qt.Horizontal)
        content.addWidget(self.vtk_widget)
        content.addWidget(image_panel)
        content.setStretchFactor(0, 1)
        content.setStretchFactor(1, 1)
        main = QSplitter(Qt.Horizontal)
        main.addWidget(control_widget)
        main.addWidget(content)
        main.setStretchFactor(0, 0)
        main.setStretchFactor(1, 1)
        main.setSizes([345, 1200])
        self.setCentralWidget(main)

        if image_path:
            self.load_image(image_path)

    def load_model(self):
        from tool.map_processing.mesh.simplify_2027_radar_mesh import read_glb

        leaves = read_glb(self.model_path)
        if not leaves:
            raise ValueError(f"模型中没有几何：{self.model_path}")
        for node_path, parts in leaves:
            component_id = component_id_from_path(node_path)
            for gltf_xyz, faces, color in parts:
                xyz = cad_mm_from_gltf_m(gltf_xyz)
                faces = np.asarray(faces, dtype=np.int64).reshape(-1, 3)
                polydata = vtkPolyData()
                vtk_points = vtkPoints()
                vtk_points.SetData(numpy_to_vtk(np.ascontiguousarray(xyz), deep=True))
                vtk_faces = np.empty((len(faces), 4), dtype=np.int64)
                vtk_faces[:, 0] = 3
                vtk_faces[:, 1:] = faces
                cells = vtkCellArray()
                cells.SetCells(len(faces), numpy_to_vtkIdTypeArray(vtk_faces.reshape(-1), deep=True))
                polydata.SetPoints(vtk_points)
                polydata.SetPolys(cells)
                normals = vtkPolyDataNormals()
                normals.SetInputData(polydata)
                normals.ConsistencyOn()
                normals.SplittingOff()
                normals.Update()
                mapper = vtkPolyDataMapper()
                mapper.SetInputConnection(normals.GetOutputPort())
                actor = vtkActor()
                actor.SetMapper(mapper)
                actor.GetProperty().SetColor(*[max(0.22, min(1.0, float(c))) for c in color[:3]])
                actor.GetProperty().SetAmbient(0.22)
                actor.GetProperty().SetDiffuse(0.78)
                actor.GetProperty().SetSpecular(0.08)
                actor.GetProperty().SetSpecularPower(12)
                self.renderer.AddActor(actor)
                self.actor_component.append((actor, component_id, [str(x) for x in node_path]))
        bounds = self.renderer.ComputeVisiblePropBounds()
        center = [(bounds[0] + bounds[1]) / 2,
                  (bounds[2] + bounds[3]) / 2,
                  (bounds[4] + bounds[5]) / 2]
        diagonal = max(np.linalg.norm(np.array([bounds[1] - bounds[0],
                                                bounds[3] - bounds[2],
                                                bounds[5] - bounds[4]])), 1.0)
        camera = self.renderer.GetActiveCamera()
        camera.SetFocalPoint(*center)
        camera.SetPosition(center[0] + diagonal * 0.9,
                           center[1] - diagonal * 1.1,
                           center[2] + diagonal * 0.75)
        camera.SetViewUp(0, 0, 1)
        self.renderer.ResetCamera()
        self.model_center = np.asarray(center)
        self.renderer.ResetCameraClippingRange()
        self.model_bounds = bounds

    def initialize_vtk(self):
        if not self.vtk_interactor.GetInitialized():
            self.vtk_interactor.Initialize()
        self.vtk_widget.GetRenderWindow().Render()

    def component_for_actor(self, picked_actor):
        if picked_actor is None:
            return None
        address = picked_actor.GetAddressAsString("")
        for actor, component_id, component_path in self.actor_component:
            if actor.GetAddressAsString("") == address:
                return component_id, component_path
        return None

    def arm_new_point(self):
        self.pick_new_point = True
        self.pair_image_point = False
        self.status.setText("新地标待拾取：在模型上按住 Shift 并左键点击一个可辨认的固定特征。")

    def on_model_click(self, interactor, _event):
        if not interactor.GetShiftKey():
            return
        x, y = interactor.GetEventPosition()
        if not self.picker.Pick(x, y, 0, self.renderer):
            self.status.setText("没有拾取到模型表面，请转动或放大视图后重试。")
            return
        component = self.component_for_actor(self.picker.GetActor())
        if component is None:
            self.status.setText("拾取位置不属于场地模型。")
            return
        xyz = np.asarray(self.picker.GetPickPosition(), dtype=np.float64)
        component_id, component_path = component
        self.show_3d_marker(xyz)
        if self.pick_new_point:
            used_ids = [int(match.group(1)) for point in self.points
                        if (match := re.fullmatch(r"LM-(\d+)", point["id"]))]
            point_id = f"LM-{max(used_ids, default=0) + 1:02d}"
            name = self.name_input.text().strip() or "未命名固定特征"
            point = {
                "id": point_id,
                "name": name,
                "role": self.role_box.currentData(),
                "component_id": component_id,
                "component_path": component_path,
                "cad_xyz_mm": xyz.tolist(),
                "image_xy_px": None,
            }
            self.points.append(point)
            self.pick_new_point = False
            self.name_input.clear()
            self.name_input.setPlaceholderText("下一个地标名称或可辨认特征")
            self.refresh_table(select_row=len(self.points) - 1)
            self.status.setText(f"已添加 {point_id}（CAD 部件 {component_id}）。请填写可重复辨认的特征名称；需要配图像时先选择该行，再点‘为选中地标配图像点’。")
        else:
            self.status.setText("已定位三维表面。点击‘拾取新三维地标’后再按 Shift+左键，新增一个地标。")

    def show_3d_marker(self, xyz):
        if self.marker_actor is not None:
            self.renderer.RemoveActor(self.marker_actor)
        diagonal = np.linalg.norm([self.model_bounds[1] - self.model_bounds[0],
                                   self.model_bounds[3] - self.model_bounds[2],
                                   self.model_bounds[5] - self.model_bounds[4]])
        sphere = vtkSphereSource()
        sphere.SetCenter(*xyz)
        sphere.SetRadius(max(diagonal / 220, 12.0))
        sphere.SetThetaResolution(18)
        sphere.SetPhiResolution(12)
        mapper = vtkPolyDataMapper()
        mapper.SetInputConnection(sphere.GetOutputPort())
        marker = vtkActor()
        marker.SetMapper(mapper)
        marker.GetProperty().SetColor(1.0, 0.58, 0.08)
        marker.GetProperty().SetAmbient(0.9)
        marker.GetProperty().SetDiffuse(0.1)
        self.renderer.AddActor(marker)
        self.marker_actor = marker
        self.vtk_widget.GetRenderWindow().Render()

    def open_image(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "打开场地照片", str(ROOT), "图像 (*.png *.jpg *.jpeg *.bmp *.tif *.tiff)")
        if path:
            self.load_image(path)

    def load_image(self, path):
        path = Path(path).resolve()
        reader = QImageReader(str(path))
        pixmap = QPixmap.fromImage(reader.read())
        if pixmap.isNull():
            QMessageBox.warning(self, "无法打开图片", f"图片读取失败：\n{path}")
            return
        if self.image_path is not None:
            answer = QMessageBox.question(
                self, "更换照片", "更换照片会清除所有现有图像配对，只保留三维地标。是否继续？",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if answer != QMessageBox.Yes:
                return
            for point in self.points:
                point["image_xy_px"] = None
        self.image_path = path
        self.image_sha256 = sha256(path)
        self.image_view.set_image(pixmap)
        self.image_title.setText(f"照片：{path.name} · {pixmap.width()}×{pixmap.height()}")
        self.refresh_table()
        lowered = path.name.lower()
        if "2026" in lowered or "image_2026" in lowered:
            self.image_role_box.setCurrentIndex(1)
        else:
            self.image_role_box.setCurrentIndex(0)
        self.status.setText("图像已载入。2026 照片会标为演练数据；只有对应 2027 场地实拍可用于 2027 对点。")

    def arm_image_pair(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.points):
            return
        if self.image_path is None:
            self.status.setText("请先打开照片，再为选中地标配图像点。")
            return
        self.pair_image_point = True
        self.pick_new_point = False
        self.status.setText(f"正在为 {self.points[row]['id']} 配对：在右侧照片上点击同一个固定特征。")

    def on_image_click(self, point):
        if not self.pair_image_point:
            return
        row = self.table.currentRow()
        if row < 0 or row >= len(self.points):
            self.status.setText("先在地标清单中选择要配对的点。")
            return
        xy = [round(float(point.x()), 3), round(float(point.y()), 3)]
        landmark = self.points[row]
        landmark["image_xy_px"] = xy
        self.pair_image_point = False
        self.image_view.add_marker(landmark["id"], xy, label=landmark["id"])
        self.refresh_table(select_row=row)
        role = self.image_role_box.currentData()
        if role == "2026_rehearsal":
            self.status.setText(f"已配对 {landmark['id']}（旧赛季演练）。该配对会在 JSON 中标记为不可用于 2027 PnP。")
        elif role == "2027_field_unverified":
            self.status.setText(f"已记录 {landmark['id']} 图像像素。对应关系仍待人工复核，不能仅凭重投影误差认定准确。")
        else:
            self.status.setText(f"已记录 {landmark['id']} 像素，但照片来源未标记。")

    def clear_image_pair(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.points):
            return
        point = self.points[row]
        point["image_xy_px"] = None
        self.image_view.remove_marker(point["id"])
        self.refresh_table(select_row=row)

    def selection_changed(self):
        row = self.table.currentRow()
        self.pair_button.setEnabled(0 <= row < len(self.points))
        if row < 0 or row >= len(self.points):
            return
        point = self.points[row]
        xyz = np.asarray(point["cad_xyz_mm"])
        self.show_3d_marker(xyz)
        if point.get("image_xy_px") is not None:
            self.image_view.centerOn(*point["image_xy_px"])

    def delete_selected(self):
        row = self.table.currentRow()
        if row < 0 or row >= len(self.points):
            return
        point = self.points.pop(row)
        self.pick_new_point = False
        self.pair_image_point = False
        self.image_view.remove_marker(point["id"])
        if self.points:
            next_row = min(row, len(self.points) - 1)
            self.refresh_table(select_row=next_row)
            self.selection_changed()
            self.status.setText(
                f"已删除 {point['id']}；当前选中 {self.points[next_row]['id']}。"
            )
            return

        self.refresh_table()
        if self.marker_actor is not None:
            self.renderer.RemoveActor(self.marker_actor)
            self.marker_actor = None
            self.vtk_widget.GetRenderWindow().Render()
        self.pair_button.setEnabled(False)
        self.status.setText(f"已删除 {point['id']}；当前没有三维地标。")

    def refresh_table(self, select_row=None):
        self.table.blockSignals(True)
        self.table.setRowCount(len(self.points))
        for row, point in enumerate(self.points):
            xyz = point["cad_xyz_mm"]
            image_xy = point.get("image_xy_px")
            values = [point["id"], point["name"],
                      "拟合" if point["role"] == "fit" else "检查",
                      ", ".join(f"{v:.1f}" for v in xyz),
                      "—" if image_xy is None else f"{image_xy[0]:.1f}, {image_xy[1]:.1f}"]
            for column, value in enumerate(values):
                self.table.setItem(row, column, QTableWidgetItem(value))
            if image_xy is not None:
                self.image_view.add_marker(point["id"], image_xy, label=point["id"])
        if select_row is not None and 0 <= select_row < len(self.points):
            self.table.selectRow(select_row)
        self.table.blockSignals(False)

    def save_points(self):
        if not self.points:
            QMessageBox.information(self, "没有地标", "请先从模型中拾取至少一个固定地标。")
            return
        default_path = ROOT / "tool/data/map2027/step-landmarks-v1.json"
        path, _ = QFileDialog.getSaveFileName(self, "保存三维地标", str(default_path), "JSON (*.json)")
        if not path:
            return
        image = None
        if self.image_path is not None:
            image = {
                "path": str(self.image_path),
                "sha256": self.image_sha256,
                "size_px": list(self.image_view.image_size),
                "role": self.image_role_box.currentData(),
            }
        data = {
            "schema": "ysu.radar.step_landmark_pairs.v1",
            "season": 2027,
            "review_status": "not_reviewed",
            "coordinate_system": "CAD XYZ absolute millimetres; glTF basis (X,Z,-Y)",
            "model": {
                "path": str(self.model_path),
                "sha256": sha256(self.model_path),
                "manifest_path": str(self.manifest_path),
                "manifest_sha256": sha256(self.manifest_path),
                "source_sha256": self.model_manifest.get("source_sha256"),
                "source_step_sha256": self.cad_manifest.get("source_sha256"),
                "coordinates": self.model_manifest.get("coordinates", {}),
            },
            "cad_manifest_sha256": sha256(self.cad_manifest_path),
            "image": image,
            "points": self.points,
            "limitations": [
                "mesh-picked coordinates come from the selected triangle and inherit the mesh discretization",
                "2026_rehearsal and unverified image pairs are not valid 2027 field correspondences",
                "PnP pose solving and physical accuracy review are not performed by this tool",
            ],
        }
        Path(path).write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        self.status.setText(f"已保存 {len(self.points)} 个三维地标：{path}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model", type=Path, default=DEFAULT_MODEL)
    parser.add_argument("--model-manifest", type=Path, default=DEFAULT_MODEL_MANIFEST)
    parser.add_argument("--image", type=Path, help="可选：加载场地照片以配对二维像素")
    args = parser.parse_args()
    QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
    QApplication.setAttribute(Qt.AA_UseHighDpiPixmaps, True)
    app = QApplication(sys.argv[:1])
    window = LandmarkPicker(args.model, args.model_manifest, args.image)
    window.show()
    QTimer.singleShot(0, window.initialize_vtk)
    return app.exec_()


if __name__ == "__main__":
    raise SystemExit(main())
