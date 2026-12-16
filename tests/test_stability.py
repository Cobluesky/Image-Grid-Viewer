import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import Mock, patch

if os.name != "nt":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pyvips
from PySide6.QtGui import QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QFileDialog, QMessageBox, QSpinBox

from app.core.grid import GridConfig
from app.core.image_region import PixelBounds
from app.core.tiled_image import TiledImageSource
from app.ui.main_window import MainWindow
from app.ui.tiled_image_canvas import TiledImageCanvas
from app.ui.zoom_panel import ZoomPanel


class StabilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        config = patch("app.ui.model_panel.QStandardPaths.writableLocation", return_value=tmp.name)
        config.start()
        self.addCleanup(config.stop)
        self.path = Path(tmp.name) / "source.png"
        pyvips.Image.xyz(2049, 801)[0].cast("ushort").pngsave(str(self.path), bitdepth=16)
        self.source = TiledImageSource(self.path)

    def test_dense_labels_fit(self):
        canvas = TiledImageCanvas()
        canvas.set_grid(GridConfig(52, 16))
        for width in (900, 1100):
            canvas.resize(width, 650)
            canvas.set_image_source(self.source)
            canvas.set_label_scale_percent(300)
            image = QImage(canvas.size(), QImage.Format.Format_RGB32)
            image.fill(0)
            with QPainter(image) as painter:
                canvas._draw_grid_and_labels(painter)
                rect = canvas._image_rect()
                self.assertLessEqual(painter.fontMetrics().horizontalAdvance("832"), rect.width() / 52)
            last = image.copy(int(rect.right() - rect.width() / 52), int(rect.bottom() - rect.height() / 16),
                              int(rect.width() / 52), int(rect.height() / 16))
            self.assertTrue(any(last.pixelColor(x, y).green() > 120
                                for x in range(last.width()) for y in range(last.height())))

    def test_roi_reassigned_after_grid_change(self):
        w = MainWindow()
        self.addCleanup(w._preview_pool.waitForDone)
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "")):
            w._open_image()
        w.columns_input.setValue(6)
        for i, controls, x in [(1, w.roi1_coords, 0), (2, w.roi2_coords, 200)]:
            for key, value in (("left", x), ("right", x + 100), ("bottom", 100)):
                control = controls[key]
                assert isinstance(control, QSpinBox)
                control.setValue(value)
            w._apply_roi_from_inputs(i)
        w._handle_canvas_click(2, 4, 1)
        w.columns_input.setValue(8)
        self.assertEqual(w.state.selected_roi_index, 1)
        self.assertEqual(w.canvas.selected_cell_bounds().left, 75)
        w._preview_pool.waitForDone()
        self.app.processEvents()
        out = self.path.with_name("cell.png")
        save = w.zoom_panel._save_handler
        assert save is not None
        self.assertTrue(save(str(out), "PNG"))
        self.assertEqual(w.canvas.selected_cell_bounds().width, 25)
        self.assertEqual(pyvips.Image.new_from_file(str(out)).width, 31)
        w._clear_single_roi(2)
        self.assertFalse(w.state.selection_active)
        self.assertFalse(w.zoom_panel._save_button.isEnabled())

    def test_empty_cell_is_rejected(self):
        from app.core.grid import CellCoordinate
        from app.core.image_region import compute_cell_bounds
        with self.assertRaises(ValueError):
            compute_cell_bounds(2, 10, GridConfig(3, 1), CellCoordinate(1, 1))
        with self.assertRaises(ValueError):
            self.source.save_region(PixelBounds(0, 0, 0, 1), str(self.path.with_name("empty.png")), "PNG")

    def test_odd_edge_tiles(self):
        for key in self.source.tile_keys_for_bounds(self.source.bounds, 2):
            self.assertFalse(self.source.render_tile_qimage(key).isNull())

    def test_png_preserves_sample_values_after_crop(self):
        self.source.apply_crop(PixelBounds(255, 0, 400, 100))
        out = self.path.with_name("export.png")
        self.source.save_region(PixelBounds(1, 0, 3, 1), str(out), "PNG")
        result = pyvips.Image.new_from_file(str(out))
        self.assertEqual(result.format, "ushort")
        self.assertEqual(result(1, 0), [257])

    def test_save_failure_is_visible(self):
        panel = ZoomPanel()
        panel.set_zoom_content(QPixmap(10, 10), lambda path, fmt: False)
        with patch.object(QFileDialog, "getSaveFileName", return_value=("out.png", "PNG")), \
                patch.object(QMessageBox, "critical") as alert:
            panel._save_current_pixmap()
            alert.assert_called_once()
            panel.set_zoom_content(QPixmap(10, 10), Mock(side_effect=OSError("write failed")))
            panel._save_current_pixmap()
            self.assertEqual(alert.call_count, 2)

    def test_clearing_unused_roi_keeps_selection_and_preview(self):
        w = MainWindow()
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "")):
            w._open_image()
        w._handle_canvas_click(0, 1, 1)
        w._preview_pool.waitForDone()
        self.app.processEvents()
        save = w.zoom_panel._save_handler
        self.assertIsNotNone(save)
        w._clear_single_roi(2)
        self.assertTrue(w.state.selection_active)
        self.assertIs(w.zoom_panel._save_handler, save)
        self.assertTrue(w.zoom_panel._save_button.isEnabled())
