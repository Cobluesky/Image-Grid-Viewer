from __future__ import annotations

import unittest

from app.core.grid import allocate_columns_by_width, compute_column_offsets, global_x_to_local_x


class GridAllocationTests(unittest.TestCase):
    def test_extreme_width_ratio_keeps_at_least_one_column_per_roi(self) -> None:
        self.assertEqual(allocate_columns_by_width(6, [1000, 1]), [5, 1])

    def test_equal_widths_split_evenly(self) -> None:
        self.assertEqual(allocate_columns_by_width(6, [100, 100]), [3, 3])

    def test_allocations_preserve_total_column_count(self) -> None:
        allocation = allocate_columns_by_width(17, [500, 250, 125])
        self.assertEqual(sum(allocation), 17)
        self.assertTrue(all(value >= 1 for value in allocation))

    def test_rejects_fewer_columns_than_regions(self) -> None:
        with self.assertRaises(ValueError):
            allocate_columns_by_width(1, [100, 100])

    def test_global_x_maps_back_to_local_x(self) -> None:
        columns = [5, 1]
        self.assertEqual(compute_column_offsets(columns), [0, 5])
        self.assertEqual(global_x_to_local_x(6, columns, 2), 1)


if __name__ == "__main__":
    unittest.main()
