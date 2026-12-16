import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

if os.name != "nt":
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
import pyvips
from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog

from app.core.image_region import PixelBounds
from app.ui.main_window import MainWindow


class WorkflowTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        config = patch("app.ui.model_panel.QStandardPaths.writableLocation", return_value=tmp.name)
        config.start()
        self.addCleanup(config.stop)
        self.folder = Path(tmp.name)
        self.path = self.folder / "image.png"
        pyvips.Image.xyz(600, 400)[0].cast("ushort").pngsave(str(self.path), bitdepth=16)
        self.w = MainWindow()
        self.addCleanup(self.w.close)
        self.addCleanup(self.w._preview_pool.waitForDone)
        with patch.object(QFileDialog, "getOpenFileName", return_value=(str(self.path), "")):
            self.w._open_image()
        self.w.columns_input.setValue(6)
        self.w.rows_input.setValue(4)

    def preview(self):
        self.w._preview_pool.waitForDone()
        self.app.processEvents()
        return self.w.zoom_panel

    def test_margin_uses_original_pixels_and_clips_at_edges(self):
        w = self.w
        w._handle_canvas_click(0, 1, 1)
        self.assertEqual(self.preview()._pixmap.width(), 110)
        with patch.object(w.canvas, "get_crop_bounds", return_value=PixelBounds(50, 50, 550, 350)):
            w._apply_crop()
        w.columns_input.setValue(5)
        w.rows_input.setValue(3)
        w._handle_canvas_click(0, 1, 1)
        panel = self.preview()
        out = self.folder / "out.png"
        self.assertTrue(panel._save_handler(str(out), "PNG"))
        result = pyvips.Image.new_from_file(str(out))
        self.assertEqual((result.width, result.height, result(0, 0)), (120, 120, [40]))
        self.assertEqual(panel._pixmap.width(), result.width)

    def test_preview_fits_after_resize(self):
        from app.ui.zoom_panel import ZoomPanel
        panel = ZoomPanel()
        self.addCleanup(panel.close)
        panel.set_zoom_pixmap(QPixmap(4000, 2000))
        panel.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        panel.show()
        for width in (320, 500):
            panel.resize(width, 350)
            self.app.processEvents()
            shown = panel._image_label.pixmap()
            self.assertLessEqual(shown.width(), panel.width())
            self.assertGreater(shown.width(), width - 40)
            self.assertAlmostEqual(shown.width() / shown.height(), 2, delta=0.02)

    def test_theme_and_splitter(self):
        w = self.w
        self.assertTrue(hasattr(w, "splitter"))
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.show()
        before = w.splitter.sizes()[0]
        w.splitter.setSizes([700, 500])
        self.assertLess(w.splitter.sizes()[0], before)
        dark = w.styleSheet()
        w.theme.setCurrentText("Light")
        self.assertNotEqual(w.styleSheet(), dark)
        w.theme.setCurrentText("Dark")
        self.assertEqual(w.styleSheet(), dark)
        w.canvas._tile_pool.waitForDone()

    def test_detail_restores_view(self):
        w = self.w
        c = w.canvas
        c.resize(900, 650)
        c.reset_view()
        before = c._image_rect()
        for escape in (True, False):
            QTest.mouseDClick(c, Qt.MouseButton.LeftButton, pos=before.center().toPoint())
            self.preview()
            self.assertTrue(hasattr(w, "detail"))
            self.assertTrue(w.detail.isVisible())
            self.assertIsNotNone(w.detail.image.original)
            self.assertAlmostEqual(w.detail.width() / w.screen().availableGeometry().width(), .7, delta=.02)
            if escape:
                QTest.keyClick(w.detail, Qt.Key.Key_Escape)
            else:
                w.detail.back.click()
            self.assertFalse(w.detail.isVisible())
            self.assertEqual(c._image_rect(), before)

    def test_named_model_round_trip(self):
        w = self.w
        self.assertTrue(hasattr(w, "models"))
        crop = PixelBounds(40, 20, 500, 350)
        with patch.object(w.canvas, "get_crop_bounds", return_value=crop):
            w._apply_crop()
        w.columns_input.setValue(12)
        w.rows_input.setValue(16)
        for idx, controls, x in [(1, w.roi1_coords, 10), (2, w.roi2_coords, 250)]:
            controls["left"].setValue(x)
            controls["right"].setValue(x + 180)
            controls["bottom"].setValue(300)
            w._apply_roi_from_inputs(idx)
        rois = w.canvas.get_rois()
        with patch("PySide6.QtWidgets.QInputDialog.getText", return_value=("Model A", True)):
            w.models.add_button.click()
        self.assertTrue(w.models.path.exists())
        w.models.reload()
        self.assertEqual(w.models.list.currentText(), "Model A")
        w._clear_rois()
        w.columns_input.setValue(2)
        w.rows_input.setValue(2)
        with patch.object(w.canvas, "get_crop_bounds", return_value=PixelBounds(0, 0, 50, 50)):
            w._apply_crop()
        w.models.apply_button.click()
        self.assertEqual(w._image_source.bounds, crop)
        self.assertEqual(w.canvas.get_rois(), rois)
        self.assertEqual((w.state.grid.columns, w.state.grid.rows), (12, 16))
        w._handle_canvas_click(2, 7, 1)
        self.assertTrue(self.preview()._save_button.isEnabled())

    def test_preview_visible_without_sidebar_scroll(self):
        w = self.w
        w.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        w.show()
        self.app.processEvents()
        self.assertFalse(w.zoom_panel.visibleRegion().isEmpty())

    def test_click_in_roi_gap_does_not_export_a_full_grid_cell(self):
        w = self.w
        w.canvas.resize(900, 650)
        w.canvas.reset_view()
        w.canvas.set_rois([PixelBounds(0, 0, 200, 400), PixelBounds(400, 0, 600, 400)])
        QTest.mouseClick(w.canvas, Qt.MouseButton.LeftButton, pos=w.canvas._image_rect().center().toPoint())
        self.assertFalse(w.state.selection_active)

    def test_bmp_export_with_margin(self):
        self.w._handle_canvas_click(0, 2, 2)
        out = self.folder / "cell.bmp"
        save = self.preview()._save_handler
        assert save is not None
        self.assertTrue(save(str(out), "BMP"))
        self.assertEqual(QPixmap(str(out)).width(), 120)

    def test_model_data_is_isolated(self):
        self.assertIn(self.folder, self.w.models.path.parents)

    def test_concurrent_model_updates(self):
        from app.ui.model_panel import ModelPanel
        a = self.w.models
        b = ModelPanel(self.w._capture_model)
        with patch("PySide6.QtWidgets.QInputDialog.getText", side_effect=[("A", True), ("B", True)]):
            a.save()
            b.save()
        self.assertEqual(set(b.records), {"A", "B"})
        with patch.object(a, "confirm", return_value=True):
            a.delete()
        self.assertEqual(set(a.records), {"B"})
        b.list.setCurrentText("A")
        with patch.object(b, "confirm", return_value=True), patch("PySide6.QtWidgets.QMessageBox.warning") as warn:
            b.delete()
            warn.assert_called_once()
        self.assertEqual(set(b.records), {"B"})

    def test_adjacent_roi_boundary(self):
        from PySide6.QtCore import QPointF
        canvas = self.w.canvas
        canvas.set_rois([PixelBounds(0, 0, 300, 400), PixelBounds(300, 0, 600, 400)])
        self.assertEqual(canvas._map_point_to_grid(QPointF(300, 50)), (2, 4, 1))
        self.assertEqual(canvas._map_point_to_grid(QPointF(300, 400))[0], 0)

    def test_detail_status_survives_resize(self):
        detail = self.w.detail
        detail.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        detail.show_module(self.w.screen(), "Test")
        self.app.processEvents()
        self.assertEqual(detail.image.text(), "Loading…")
        detail.image.setText("Preview unavailable")
        detail.resize(500, 400)
        self.app.processEvents()
        self.assertEqual(detail.image.text(), "Preview unavailable")
