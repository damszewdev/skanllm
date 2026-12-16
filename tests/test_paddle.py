import unittest

import numpy as np
from PIL import Image, ImageDraw

from skanllm_core.engines.paddle import _layout_detections, _projection_crops


class PaddleLayoutTests(unittest.TestCase):
    def outputs(self):
        rows = np.zeros((300, 10), np.float32)
        rows[0] = [17, 0.95, 20, 30, 120, 30, 120, 70, 20, 70]
        rows[1] = [22, 0.9, 20, 90, 180, 90, 180, 120, 20, 120]
        counts = np.array([2], np.int32)
        queries = np.zeros((1, 300), np.int64)
        queries[0, 1] = 1
        relative = np.zeros((1, 300, 300), np.float32)
        successor = np.zeros((1, 300, 300), np.float32)
        warp = np.zeros((1, 5), np.float32)
        return [rows, counts, queries, relative, successor, warp]

    def test_detections_keep_labels_boxes_and_order(self):
        detections = _layout_detections(self.outputs(), 200, 200, threshold=0.5)

        self.assertEqual(len(detections), 2)
        self.assertEqual(detections[0]["label"], "paragraph_title")
        self.assertEqual(detections[0]["bbox"], [20, 30, 120, 70])
        self.assertEqual(detections[1]["label"], "text")

    def test_projection_splits_text_lines(self):
        image = Image.new("RGB", (120, 100), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle([10, 10, 110, 20], fill="black")
        draw.rectangle([10, 40, 110, 52], fill="black")
        crops = _projection_crops(np.asarray(image)[:, :, ::-1])

        self.assertEqual(len(crops), 2)
        self.assertGreater(crops[0].shape[0], 5)
        self.assertGreater(crops[1].shape[0], 5)


if __name__ == "__main__":
    unittest.main()
