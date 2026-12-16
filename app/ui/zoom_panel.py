from __future__ import annotations

from collections.abc import Callable
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFrame, QLabel, QMessageBox, QPushButton, QSizePolicy, QVBoxLayout,
)


class FitImage(QLabel):
    def __init__(self):
        super().__init__()
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.setStyleSheet("background: #101318; color: #b9c0ca; border-radius: 5px;")
        self.original = None

    def display(self, pixmap):
        self.original = pixmap
        if not pixmap or pixmap.isNull():
            self.setText("Select a module")
            return
        self.setPixmap(pixmap.scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio,
                                     Qt.TransformationMode.SmoothTransformation))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.original is not None and not self.original.isNull():
            self.display(self.original)


class DetailDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowModality(Qt.WindowModality.WindowModal)
        layout = QVBoxLayout(self)
        self.image = FitImage()
        layout.addWidget(self.image, 1)
        self.back = QPushButton("Back  ·  Esc")
        self.back.clicked.connect(self.reject)
        layout.addWidget(self.back)

    def show_module(self, screen, title):
        area = screen.availableGeometry()
        self.resize(area.size() * 0.7)
        self.move(area.center() - self.rect().center())
        self.setWindowTitle(title)
        self.image.display(None)
        self.image.setText("Loading…")
        self.open()


class ZoomPanel(QFrame):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(230, 240)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 4, 0, 0)
        layout.addWidget(QLabel("Export preview  ·  10% margin"))
        self._image_label = FitImage()
        layout.addWidget(self._image_label, 1)
        self._save_button = QPushButton("Save image…")
        self._save_button.clicked.connect(self._save_current_pixmap)
        layout.addWidget(self._save_button)
        self.set_zoom_content(None, None)

    def set_zoom_content(self, pixmap: QPixmap | None,
                         save_handler: Callable[[str, str], bool] | None) -> None:
        self._pixmap = pixmap
        self._save_handler = save_handler
        self._image_label.display(pixmap)
        self._save_button.setEnabled(bool(pixmap and not pixmap.isNull()))

    def set_zoom_pixmap(self, pixmap: QPixmap | None) -> None:
        self.set_zoom_content(pixmap, None)

    def _save_current_pixmap(self) -> None:
        if not self._pixmap or self._pixmap.isNull():
            return

        path, selected_filter = QFileDialog.getSaveFileName(
            self,
            "Save Cell Image As",
            "cell_preview.png",
            "PNG Image (*.png);;JPEG Image (*.jpg *.jpeg);;Bitmap Image (*.bmp)",
        )
        if not path:
            return

        file_format = "PNG"
        if "JPEG" in selected_filter:
            file_format = "JPG"
        elif "Bitmap" in selected_filter:
            file_format = "BMP"
        try:
            if self._save_handler is not None:
                saved = self._save_handler(path, file_format)
            else:
                saved = self._pixmap.save(path, file_format)
            if not saved:
                raise OSError(f"Could not write {path}")
        except Exception as error:
            QMessageBox.critical(self, "Save failed", str(error))
