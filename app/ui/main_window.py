from __future__ import annotations
from pathlib import Path
from PySide6.QtCore import QObject, QRunnable, QThreadPool, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPixmap
from PySide6.QtWidgets import (
    QComboBox, QSplitter, QColorDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QMainWindow, QMessageBox, QPushButton, QScrollArea, QSpinBox, QVBoxLayout, QWidget, QGroupBox, QCheckBox
)
from app.core.grid import MAX_COLUMNS, MAX_ROWS, allocate_columns_by_width, compute_label
from app.core.image_region import PixelBounds
from app.core.tiled_image import TiledImageSource
from app.models.state import AppState
from app.ui.tiled_image_canvas import TiledImageCanvas
from app.ui.model_panel import ModelPanel, decode_model
from app.ui.zoom_panel import DetailDialog, ZoomPanel

DARK_STYLE = """
QMainWindow { background-color: #1a1a1a; }
QWidget { color: #e0e0e0; font-family: 'Segoe UI', sans-serif; }
QGroupBox { 
    font-weight: bold; border: 1px solid #333333; border-radius: 6px; 
    margin-top: 12px; padding-top: 10px; color: #007acc;
}
QGroupBox::title { subcontrol-origin: margin; left: 8px; padding: 0 3px; }
QPushButton { 
    background-color: #333333; border: 1px solid #444444; border-radius: 4px; 
    padding: 6px; min-height: 20px; color: #ffffff;
}
QPushButton:hover { background-color: #444444; }
QPushButton#Primary { background-color: #007acc; border: none; font-weight: bold; }
QPushButton#Primary:hover { background-color: #0098ff; }
QPushButton#Danger { color: #ff6b6b; border: 1px solid #663333; }
QPushButton#Danger:hover { background-color: #442222; }
QPushButton:checked { background-color: #005a9e; border-color: #007acc; }
QSpinBox { 
    background-color: #252525; border: 1px solid #333333; border-radius: 4px; 
    padding: 4px; color: #ffffff; 
}
QLabel#InfoValue { color: #aaaaaa; font-family: 'Consolas', monospace; }
"""

DARK_STYLE += """
QDialog, QComboBox, QComboBox QAbstractItemView { background: #252525; color: #eee; }
QComboBox { padding: 6px; border: 1px solid #454545; border-radius: 4px; }
QSplitter::handle { background: #414652; }
QSplitter::handle:hover { background: #007acc; }
QPushButton:disabled { color: #888; }
"""
LIGHT_STYLE = DARK_STYLE + """
QMainWindow, QDialog { background: #f3f6fa; }
QWidget, QLabel#InfoValue { color: #203246; }
QGroupBox { color: #185389; border-color: #c7d2df; }
QSpinBox, QComboBox, QComboBox QAbstractItemView, QPushButton {
    background: white; color: #203246; border-color: #b6c5d6;
}
QPushButton:hover { background: #deedff; }
QPushButton#Primary, QPushButton:checked { background: #005a9e; color: white; }
QPushButton#Danger { color: #ad2431; border-color: #dcafb6; }
QPushButton#Danger:hover { background: #ffe6e6; }
QSplitter::handle { background: #c7d2df; }
"""

COLOR_DIALOG_STYLE = """
QColorDialog {
    background-color: #111111;
}
QWidget {
    background-color: #111111;
    color: #e0e0e0;
}
QLabel {
    color: #d0d0d0;
}
QPushButton {
    background-color: #2a2a2a;
    border: 1px solid #444444;
    border-radius: 4px;
    padding: 6px 10px;
    color: #ffffff;
    min-height: 20px;
}
QPushButton:hover {
    background-color: #3a3a3a;
}
QSpinBox, QLineEdit {
    background-color: #1a1a1a;
    border: 1px solid #333333;
    border-radius: 4px;
    color: #ffffff;
    padding: 4px;
}
"""


class _PreviewSignals(QObject):
    loaded = Signal(int, object, object, object)
    failed = Signal(int, str)


class _PreviewRunnable(QRunnable):
    def __init__(
        self,
        source: TiledImageSource,
        bounds: PixelBounds,
        generation: int,
    ) -> None:
        super().__init__()
        self.source = source
        self.bounds = bounds
        self.generation = generation
        self.signals = _PreviewSignals()

    def run(self) -> None:
        try:
            image = self.source.extract_region_preview_qimage(self.bounds)
        except Exception as exc:
            self.signals.failed.emit(self.generation, str(exc))
            return
        self.signals.loaded.emit(self.generation, self.source, self.bounds, image)


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.state = AppState()
        self._image_source: TiledImageSource | None = None
        self._preview_pool = QThreadPool(self)
        self._preview_pool.setMaxThreadCount(2)
        self._preview_generation = 0
        self.setWindowTitle("Image Grid Viewer")
        self.setAcceptDrops(True)
        self.resize(1300, 900)
        self.setStyleSheet(DARK_STYLE)

        central = QWidget()
        self.setCentralWidget(central)
        root = QHBoxLayout(central)
        root.setContentsMargins(15, 15, 15, 15)
        root.setSpacing(15)

        self.canvas = TiledImageCanvas()
        self.splitter = QSplitter(Qt.Orientation.Horizontal)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(7)
        root.addWidget(self.splitter)
        self.splitter.addWidget(self.canvas)

        # Sidebar setup
        sidebar_scroll = QScrollArea()
        sidebar_scroll.setWidgetResizable(True)
        sidebar_scroll.setFrameShape(QFrame.Shape.NoFrame)
        sidebar_scroll.setMinimumWidth(310)
        sidebar_scroll.setStyleSheet("QScrollArea { background: transparent; }")
        sidebar_host = QWidget()
        sidebar = QVBoxLayout(sidebar_host)
        sidebar.setContentsMargins(0, 0, 5, 0)
        sidebar.setSpacing(10)

        self.theme = QComboBox()
        self.theme.addItems(["Dark", "Light"])
        self.theme.currentTextChanged.connect(self._set_theme)
        sidebar.addWidget(self.theme)

        # --- File & Tools ---
        file_group = QGroupBox("TOOLS")
        file_l = QVBoxLayout(file_group)
        self.open_button = QPushButton("Open Image...")
        self.open_button.setObjectName("Primary")
        self.reset_view_button = QPushButton("Reset View")
        self.crop_mode_button = QPushButton("Crop Mode")
        self.crop_mode_button.setCheckable(True)
        self.apply_crop_button = QPushButton("Apply Crop")
        self.cancel_crop_button = QPushButton("Cancel Crop")
        self.apply_crop_button.setEnabled(False)
        self.cancel_crop_button.setEnabled(False)
        file_l.addWidget(self.open_button)
        file_l.addWidget(self.reset_view_button)
        file_l.addWidget(self.crop_mode_button)
        file_l.addWidget(self.apply_crop_button)
        file_l.addWidget(self.cancel_crop_button)
        sidebar.addWidget(file_group)
        self.models = ModelPanel(self._capture_model, self._apply_model)
        sidebar.addWidget(self.models)

        # --- ROI Controls ---
        roi_group = QGroupBox("REGION OF INTEREST")
        roi_l = QVBoxLayout(roi_group)
        self.roi1_button = QPushButton("Define ROI 1")
        self.roi1_button.setCheckable(True)
        self.roi2_button = QPushButton("Define ROI 2")
        self.roi2_button.setCheckable(True)
        self.clear_roi_button = QPushButton("Clear All ROIs")
        self.clear_roi_button.setObjectName("Danger")
        roi_l.addWidget(self.roi1_button)
        roi_l.addWidget(self.roi2_button)
        self.roi1_coords = self._create_roi_coord_group("ROI 1")
        self.roi2_coords = self._create_roi_coord_group("ROI 2")
        roi_l.addWidget(self.roi1_coords["group"])
        roi_l.addWidget(self.roi2_coords["group"])
        roi_l.addWidget(self.clear_roi_button)
        sidebar.addWidget(roi_group)

        # --- Grid Config ---
        grid_group = QGroupBox("GRID CONFIG")
        grid_l = QFormLayout(grid_group)
        self.columns_input = QSpinBox()
        self.columns_input.setRange(1, MAX_COLUMNS)
        self.rows_input = QSpinBox()
        self.rows_input.setRange(1, MAX_ROWS)
        self.cell_x_input = QSpinBox()
        self.cell_y_input = QSpinBox()
        self.cell_x_input.setRange(1, self.state.grid.columns)
        self.cell_y_input.setRange(1, self.state.grid.rows)
        self.cell_x_input.setValue(self.state.selected_cell.x)
        self.cell_y_input.setValue(self.state.selected_cell.y)
        self.label_scale_input = QSpinBox()
        self.label_scale_input.setRange(50, 300)
        self.label_scale_input.setSuffix("%")
        self.label_toggle = QCheckBox("Show Labels")
        self.label_toggle.setChecked(self.state.label_visible)
        self.apply_selection_button = QPushButton("Apply Selection")
        self.unselect_button = QPushButton("Unselect")
        self.label_color_button = QPushButton("Pick Color")
        grid_l.addRow("Cols:", self.columns_input)
        grid_l.addRow("Rows:", self.rows_input)
        grid_l.addRow("Cell X:", self.cell_x_input)
        grid_l.addRow("Cell Y:", self.cell_y_input)
        grid_l.addRow("", self.apply_selection_button)
        grid_l.addRow("", self.unselect_button)
        grid_l.addRow("Label Size:", self.label_scale_input)
        grid_l.addRow("", self.label_toggle)
        grid_l.addRow("Color:", self.label_color_button)
        sidebar.addWidget(grid_group)

        # --- Status Info ---
        status_group = QGroupBox("STATUS")
        status_l = QVBoxLayout(status_group)
        self.image_info = QLabel("No Image")
        self.label_info = QLabel("Label: -")
        for lbl in (self.image_info, self.label_info):
            lbl.setWordWrap(True)
            lbl.setObjectName("InfoValue")
            status_l.addWidget(lbl)

        self.detail = DetailDialog(self)
        self.zoom_panel = ZoomPanel()
        status_l.addWidget(self.zoom_panel)
        status_group.setMinimumWidth(280)

        sidebar.addStretch(1)
        sidebar_scroll.setWidget(sidebar_host)
        sidebar_host.setAutoFillBackground(False)
        controls = QWidget()
        stack = QVBoxLayout(controls)
        stack.setContentsMargins(0, 0, 0, 0)
        stack.addWidget(sidebar_scroll, 3)
        stack.addWidget(status_group, 2)
        self.splitter.addWidget(controls)
        self.splitter.setSizes([940, 330])
        self.splitter.setStretchFactor(0, 1)
        self.splitter.setStretchFactor(1, 0)

        # Signal Connections
        self.open_button.clicked.connect(self._open_image)
        self.reset_view_button.clicked.connect(self.canvas.reset_view)
        self.crop_mode_button.toggled.connect(self._handle_crop_mode_toggled)
        self.roi1_button.toggled.connect(lambda c: self._handle_roi_button_toggled(1, c))
        self.roi2_button.toggled.connect(lambda c: self._handle_roi_button_toggled(2, c))
        self.clear_roi_button.clicked.connect(self._clear_rois)
        self.apply_crop_button.clicked.connect(self._apply_crop)
        self.cancel_crop_button.clicked.connect(self._cancel_crop)
        self.columns_input.valueChanged.connect(self._handle_grid_change)
        self.rows_input.valueChanged.connect(self._handle_grid_change)
        self.label_scale_input.valueChanged.connect(self._handle_label_scale_change)
        self.apply_selection_button.clicked.connect(self._apply_selection_from_inputs)
        self.unselect_button.clicked.connect(self._clear_selection)
        self.label_toggle.toggled.connect(self._handle_label_toggle)
        self.label_color_button.clicked.connect(self._pick_label_color)
        self.canvas.cellActivated.connect(self._open_detail)
        self.canvas.cellClicked.connect(self._handle_canvas_click)
        self.canvas.cropSelectionChanged.connect(self._handle_crop_selection_changed)
        self.canvas.roiChanged.connect(self._handle_roi_changed)

        # Initial State
        self.columns_input.setValue(self.state.grid.columns)
        self.rows_input.setValue(self.state.grid.rows)
        self.label_scale_input.setValue(self.state.label_scale_percent)
        self.canvas.set_label_visible(self.state.label_visible)
        self.canvas.set_label_color(self.state.label_color_hex)
        self._update_label_color_button()
        self._update_roi_input_ranges()
        self._sync_roi_inputs()

    def _set_theme(self, name: str) -> None:
        self.setStyleSheet(LIGHT_STYLE if name == "Light" else DARK_STYLE)
        self.canvas.setStyleSheet("background: #e2e8f0; border: 1px solid #bccad8;" if name == "Light"
                                  else "background: #121212; border: 1px solid #333; border-radius: 4px;")

    def _create_roi_coord_group(self, title: str) -> dict[str, object]:
        group = QGroupBox(title)
        layout = QFormLayout(group)

        left = QSpinBox()
        top = QSpinBox()
        right = QSpinBox()
        bottom = QSpinBox()
        for widget in (left, top, right, bottom):
            widget.setRange(0, 999999)

        apply_button = QPushButton("Apply ROI")
        clear_button = QPushButton("Clear ROI")

        layout.addRow("Left:", left)
        layout.addRow("Top:", top)
        layout.addRow("Right:", right)
        layout.addRow("Bottom:", bottom)
        layout.addRow("", apply_button)
        layout.addRow("", clear_button)

        roi_index = 1 if title.endswith("1") else 2
        apply_button.clicked.connect(lambda: self._apply_roi_from_inputs(roi_index))
        clear_button.clicked.connect(lambda: self._clear_single_roi(roi_index))

        return {
            "group": group,
            "left": left,
            "top": top,
            "right": right,
            "bottom": bottom,
            "apply": apply_button,
            "clear": clear_button,
        }

    @staticmethod
    def _dropped_preset(event):
        urls = event.mimeData().urls()
        if len(urls) == 1 and urls[0].isLocalFile() and event.possibleActions() & Qt.DropAction.CopyAction:
            path = Path(urls[0].toLocalFile())
            if path.suffix.lower() == ".json":
                return path
        return None

    def dragEnterEvent(self, event):
        if self._dropped_preset(event):
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()

    def dropEvent(self, event):
        path = self._dropped_preset(event)
        if path:
            event.setDropAction(Qt.DropAction.CopyAction)
            event.accept()
            self.models.load_path(path)

    def closeEvent(self, event):
        if self.models.can_discard():
            super().closeEvent(event)
        else:
            event.ignore()

    def _capture_model(self):
        source = self._image_source
        if source is None:
            return None
        return source.original_bounds, source.bounds, self.canvas.get_rois(), self.state.grid

    def _apply_model(self, data) -> bool:
        source = self._image_source
        if source is None:
            QMessageBox.information(self, "Model", "Open an image first.")
            return False
        try:
            crop, rois, grid = decode_model(data, source.original_bounds)
            # Always use original coordinates, even when applying the same model twice.
            restored = TiledImageSource(source.path)
            if restored.original_bounds != source.original_bounds:
                raise ValueError("Image dimensions changed. Reopen the image.")
            restored.apply_crop(crop)
        except Exception as error:
            QMessageBox.warning(self, "Cannot apply model", str(error))
            return False
        self._invalidate_preview_requests()
        self._cancel_crop()
        self.roi1_button.setChecked(False)
        self.roi2_button.setChecked(False)
        self._clear_rois()
        self._image_source = restored
        self.state.image.width, self.state.image.height = restored.width, restored.height
        self.canvas.set_image_source(restored)
        self.columns_input.setValue(grid.columns)
        self.rows_input.setValue(grid.rows)
        for roi, bounds in zip(self.state.rois, rois, strict=True):
            roi.bounds = bounds
        self.canvas.set_rois(rois)
        self._update_roi_input_ranges()
        self._sync_roi_inputs()
        self._refresh_summary()
        return True

    def _open_image(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Open Image", "", "Images (*.png *.jpg *.jpeg *.bmp *.webp)")
        if not path: return
        try:
            self._invalidate_preview_requests()
            self._image_source = TiledImageSource(Path(path))
            self.state.image.width = self._image_source.width
            self.state.image.height = self._image_source.height
            self.state.image.path = Path(path)
            self.canvas.set_image_source(self._image_source)
            self._clear_rois()
            self._update_roi_input_ranges()
            self._sync_roi_inputs()
            self._refresh_summary()
        except Exception as e:
            QMessageBox.critical(self, "Error", str(e))

    def _handle_grid_change(self) -> None:
        defined_roi_count = sum(1 for roi in self.state.rois if roi.bounds is not None)
        columns = self.columns_input.value()
        if defined_roi_count > 0 and columns < defined_roi_count:
            columns = defined_roi_count
            self.columns_input.blockSignals(True)
            self.columns_input.setValue(columns)
            self.columns_input.blockSignals(False)

        self.state.grid = self.state.grid.__class__(columns=columns, rows=self.rows_input.value())
        self.cell_x_input.setRange(1, self.state.grid.columns)
        self.cell_y_input.setRange(1, self.state.grid.rows)
        self.state.selected_cell = self.state.selected_cell.__class__(
            x=min(self.state.selected_cell.x, self.state.grid.columns),
            y=min(self.state.selected_cell.y, self.state.grid.rows),
        )
        self.cell_x_input.setValue(self.state.selected_cell.x)
        self.cell_y_input.setValue(self.state.selected_cell.y)
        self.canvas.set_grid(self.state.grid)
        if self.state.selection_active:
            self.state.selected_roi_index = self._roi_index_for_global_x(self.state.selected_cell.x)
            self.canvas.set_selected_cell(self.state.selected_cell)
            self.canvas.set_selected_roi_index(self.state.selected_roi_index)
        self._refresh_summary()

    def _open_detail(self, roi: int, x: int, y: int) -> None:
        self._handle_canvas_click(roi, x, y)
        if self.state.selection_active:
            self.detail.show_module(self.screen(), f"Module {x}, {y}")

    def _handle_canvas_click(self, r_idx: int, x: int, y: int) -> None:
        self.state.selected_roi_index = r_idx
        self.state.selected_cell = self.state.selected_cell.__class__(x=x, y=y)
        self.state.selection_active = True
        self.cell_x_input.setValue(x)
        self.cell_y_input.setValue(y)
        self.canvas.set_selected_cell(self.state.selected_cell)
        self.canvas.set_selected_roi_index(r_idx)
        self.canvas.set_selection_active(True)
        self._refresh_summary()

    def _apply_selection_from_inputs(self) -> None:
        if not self._image_source:
            return
        self.state.selected_cell = self.state.selected_cell.__class__(
            x=self.cell_x_input.value(),
            y=self.cell_y_input.value(),
        )
        self.state.selected_roi_index = self._roi_index_for_global_x(self.state.selected_cell.x)
        self.state.selection_active = True
        self.canvas.set_selected_cell(self.state.selected_cell)
        self.canvas.set_selected_roi_index(self.state.selected_roi_index)
        self.canvas.set_selection_active(True)
        self._refresh_summary()

    def _clear_selection(self) -> None:
        self.state.selection_active = False
        self.state.selected_roi_index = 0
        self.canvas.set_selected_roi_index(0)
        self.canvas.set_selection_active(False)
        self._refresh_summary()

    def _handle_roi_button_toggled(self, idx: int, checked: bool) -> None:
        if checked:
            self.crop_mode_button.setChecked(False)
            self.canvas.clear_crop_selection()
            if idx == 1:
                self.roi2_button.setChecked(False)
            else:
                self.roi1_button.setChecked(False)
            self.canvas.start_roi_definition(idx)
        else:
            self.canvas.start_roi_definition(0)

    def _handle_roi_changed(self, idx: int, defined: bool) -> None:
        if defined:
            self.state.rois[idx - 1].bounds = self.canvas.get_rois()[idx - 1]
            self._ensure_grid_covers_defined_rois()
            self.state.selected_roi_index = 0
            self.state.selection_active = False
            self.canvas.set_selected_roi_index(0)
            self.canvas.set_selection_active(False)
            self.roi1_button.setChecked(False)
            self.roi2_button.setChecked(False)
            self._sync_roi_inputs()
            self._refresh_summary()

    def _clear_rois(self) -> None:
        for r in self.state.rois:
            r.bounds = None
        self.canvas.clear_rois()
        self.state.selected_roi_index = 0
        self.state.selection_active = False
        self.canvas.set_selected_roi_index(0)
        self.canvas.set_selection_active(False)
        self._sync_roi_inputs()
        self._refresh_summary()

    def _clear_single_roi(self, roi_index: int) -> None:
        if self.state.rois[roi_index - 1].bounds is None:
            return
        self.state.rois[roi_index - 1].bounds = None
        self.canvas.set_rois([r.bounds for r in self.state.rois])
        if self.state.selection_active:
            self.state.selected_roi_index = 0
            self.state.selection_active = False
            self.canvas.set_selected_roi_index(0)
            self.canvas.set_selection_active(False)
        self._sync_roi_inputs()
        self._refresh_summary()

    def _handle_label_scale_change(self) -> None:
        self.state.label_scale_percent = self.label_scale_input.value()
        self.canvas.set_label_scale_percent(self.state.label_scale_percent)

    def _handle_label_toggle(self, checked: bool) -> None:
        self.state.label_visible = checked
        self.canvas.set_label_visible(checked)

    def _pick_label_color(self) -> None:
        dialog = QColorDialog(QColor(self.state.label_color_hex), self)
        dialog.setWindowTitle("Select Label Color")
        dialog.setOption(QColorDialog.ColorDialogOption.ShowAlphaChannel, False)
        dialog.setOption(QColorDialog.ColorDialogOption.DontUseNativeDialog, True)
        if self.theme.currentText() == "Dark":
            dialog.setStyleSheet(COLOR_DIALOG_STYLE)
        if dialog.exec():
            color = dialog.selectedColor()
            if color.isValid():
                self.state.label_color_hex = color.name()
                self.canvas.set_label_color(color)
                self._update_label_color_button()

    def _update_label_color_button(self) -> None:
        c = self.state.label_color_hex
        self.label_color_button.setStyleSheet(
            f"background-color: {c}; color: {'#000' if QColor(c).lightness() > 150 else '#fff'};")

    def _handle_crop_mode_toggled(self, c: bool) -> None:
        if c: self.roi1_button.setChecked(False); self.roi2_button.setChecked(False)
        self.canvas.set_crop_mode(c)
        self.cancel_crop_button.setEnabled(c or self.canvas.has_crop_selection())

    def _handle_crop_selection_changed(self, has_selection: bool) -> None:
        self.apply_crop_button.setEnabled(has_selection)
        self.cancel_crop_button.setEnabled(self.crop_mode_button.isChecked() or has_selection)

    def _apply_crop(self) -> None:
        b = self.canvas.get_crop_bounds()
        if b and self._image_source:
            self._invalidate_preview_requests()
            self._image_source.apply_crop(b)
            self.state.image.width = self._image_source.width
            self.state.image.height = self._image_source.height
            self.canvas.set_image_source(self._image_source)
            self.crop_mode_button.setChecked(False)
            self.apply_crop_button.setEnabled(False)
            self.cancel_crop_button.setEnabled(False)
            self._clear_rois()
            self._update_roi_input_ranges()
            self._sync_roi_inputs()

    def _cancel_crop(self) -> None:
        self.canvas.clear_crop_selection()
        self.apply_crop_button.setEnabled(False)
        self.cancel_crop_button.setEnabled(False)
        if self.crop_mode_button.isChecked():
            self.crop_mode_button.setChecked(False)

    def _refresh_summary(self) -> None:
        if not self._image_source:
            return
        self.image_info.setText(
            f"Size: {self.state.image.width}x{self.state.image.height}\nPath: {self.state.image.path.name}"
        )

        if self.state.selection_active:
            try:
                cell_b = self.canvas.selected_cell_bounds()
            except ValueError as error:
                self._clear_selection()
                self.label_info.setText(str(error))
                return
            lbl = compute_label(self.state.grid, self.state.selected_cell)

            self.label_info.setText(
                f"Label: {lbl}\nRegion: L{cell_b.left} T{cell_b.top} R{cell_b.right} B{cell_b.bottom}")
            self._request_preview(cell_b)
        else:
            self._invalidate_preview_requests()
            self.label_info.setText("Label: -")
            self.zoom_panel.set_zoom_content(None, None)

    def _update_roi_input_ranges(self) -> None:
        width = max(0, self.state.image.width)
        height = max(0, self.state.image.height)
        for roi_inputs in (self.roi1_coords, self.roi2_coords):
            roi_inputs["left"].setRange(0, width)
            roi_inputs["right"].setRange(0, width)
            roi_inputs["top"].setRange(0, height)
            roi_inputs["bottom"].setRange(0, height)

    def _sync_roi_inputs(self) -> None:
        for roi_state, roi_inputs in zip(self.state.rois, (self.roi1_coords, self.roi2_coords), strict=False):
            bounds = roi_state.bounds
            values = (0, 0, 0, 0) if bounds is None else (bounds.left, bounds.top, bounds.right, bounds.bottom)
            for key, value in zip(("left", "top", "right", "bottom"), values, strict=False):
                widget = roi_inputs[key]
                widget.blockSignals(True)
                widget.setValue(value)
                widget.blockSignals(False)

    def _apply_roi_from_inputs(self, roi_index: int) -> None:
        if not self._image_source:
            return

        roi_inputs = self.roi1_coords if roi_index == 1 else self.roi2_coords
        left = roi_inputs["left"].value()
        top = roi_inputs["top"].value()
        right = roi_inputs["right"].value()
        bottom = roi_inputs["bottom"].value()

        left, right = sorted((left, right))
        top, bottom = sorted((top, bottom))
        if right - left < 2 or bottom - top < 2:
            QMessageBox.warning(self, "Invalid ROI", "ROI must be at least 2 pixels wide and high.")
            return

        bounds = PixelBounds(left=left, top=top, right=right, bottom=bottom)
        self.state.rois[roi_index - 1].bounds = bounds
        self._ensure_grid_covers_defined_rois()
        self.state.selected_roi_index = 0
        self.state.selection_active = False
        self.canvas.set_selected_roi_index(0)
        self.canvas.set_selection_active(False)
        self.canvas.set_rois([r.bounds for r in self.state.rois])
        self.roi1_button.setChecked(False)
        self.roi2_button.setChecked(False)
        self._sync_roi_inputs()
        self._refresh_summary()

    def _ensure_grid_covers_defined_rois(self) -> None:
        defined_count = sum(1 for roi in self.state.rois if roi.bounds is not None)
        if defined_count > 0 and self.columns_input.value() < defined_count:
            self.columns_input.setValue(defined_count)

    def _roi_index_for_global_x(self, global_x: int) -> int:
        ordered = sorted(
            [(index + 1, roi.bounds) for index, roi in enumerate(self.state.rois) if roi.bounds is not None],
            key=lambda item: (item[1].left, item[1].top),
        )
        if not ordered:
            return 0

        columns_per_roi = allocate_columns_by_width(
            self.state.grid.columns,
            [bounds.width for _, bounds in ordered],
        )
        offset = 0
        for (roi_index, _), column_count in zip(ordered, columns_per_roi, strict=False):
            if offset < global_x <= offset + column_count:
                return roi_index
            offset += column_count
        return 0

    def _request_preview(self, bounds: PixelBounds) -> None:
        source = self._image_source
        if source is None:
            return

        self._preview_generation += 1
        generation = self._preview_generation
        self.zoom_panel.set_zoom_content(None, None)

        self._preview_pool.clear()
        frame, export = source.export_region(bounds)
        worker = _PreviewRunnable(frame, export, generation)
        worker.signals.loaded.connect(self._handle_preview_loaded)
        worker.signals.failed.connect(self._handle_preview_failed)
        self._preview_pool.start(worker)

    def _handle_preview_loaded(
        self,
        generation: int,
        source: TiledImageSource,
        bounds: PixelBounds,
        image: QImage,
    ) -> None:
        if generation != self._preview_generation or image.isNull():
            return
        pixmap = QPixmap.fromImage(image)
        if self.detail.isVisible():
            self.detail.image.display(pixmap)
        self.zoom_panel.set_zoom_content(
            pixmap,
            lambda path, file_format, source=source, bounds=bounds: source.save_region(bounds, path, file_format),
        )

    def _handle_preview_failed(self, generation: int, _message: str) -> None:
        if generation != self._preview_generation:
            return
        self.zoom_panel.set_zoom_content(None, None)
        if self.detail.isVisible():
            self.detail.image.setText("Preview unavailable")

    def _invalidate_preview_requests(self) -> None:
        self._preview_generation += 1
        self._preview_pool.clear()
