import unittest
from types import SimpleNamespace

from PIL import Image, ImageDraw

from skanllm_core import grounding


class GroundingExtractionTests(unittest.TestCase):
    def test_pleias_json_normalises_image_regions_and_skips_text_or_tiny(self):
        payload = {
            "markdown": "# Strona",
            "json": {
                "page": {"width": 1000, "height": 1000},
                "elements": [
                    {"id": "e0", "type": "paragraph", "bbox": [0, 0, 1000, 100], "text": "Tekst"},
                    {"id": "r0", "type": "image", "bbox": [100, 200, 500, 600], "text": ""},
                    {"id": "r1", "type": "image", "bbox": [0, 0, 5, 5], "text": ""},
                    {"id": "r2", "type": "signature", "bbox": [600, 700, 800, 800], "text": ""},
                ],
            },
        }
        regions = grounding.regions_from_pleias_json(payload)

        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0].bbox, (0.1, 0.2, 0.5, 0.6))
        self.assertEqual(regions[0].label, "image")
        self.assertEqual(regions[0].source, "pleias")

    def test_pleias_can_request_extra_region_types(self):
        payload = {"elements": [{"type": "signature", "bbox": [600, 700, 800, 800]}]}
        regions = grounding.regions_from_pleias_json(payload, include=("signature",))
        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0].label, "signature")

    def test_liteparse_figure_blocks_use_page_points(self):
        page = SimpleNamespace(
            page_num=1,
            width=1000.0,
            height=1400.0,
            blocks=[
                SimpleNamespace(kind="paragraph", bbox=SimpleNamespace(x=10, y=10, width=100, height=20)),
                SimpleNamespace(kind="figure", bbox=SimpleNamespace(x=100, y=280, width=500, height=420)),
            ],
        )
        result = SimpleNamespace(pages=[page], images=[])
        regions = grounding.regions_from_liteparse(result)

        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0].label, "figure")
        self.assertAlmostEqual(regions[0].bbox[0], 0.1)
        self.assertAlmostEqual(regions[0].bbox[1], 0.2)
        self.assertAlmostEqual(regions[0].bbox[2], 0.6)
        self.assertAlmostEqual(regions[0].bbox[3], 0.5)

    def test_liteparse_falls_back_to_extracted_images(self):
        page = SimpleNamespace(page_num=2, width=1000.0, height=2000.0, blocks=[])
        image = SimpleNamespace(page=2, bbox=SimpleNamespace(x=50, y=100, width=200, height=400))
        result = SimpleNamespace(pages=[page], images=[image])
        regions = grounding.regions_from_liteparse(result, page_index=0)
        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0].label, "image")
        self.assertAlmostEqual(regions[0].bbox[0], 0.05)
        self.assertAlmostEqual(regions[0].bbox[3], 0.25)

    def test_paddle_pixel_regions_are_normalised(self):
        regions = grounding.regions_from_paddle_regions(
            [
                {"label": "image", "bbox": [100, 200, 300, 400]},
                {"label": "text", "bbox": [0, 0, 100, 100]},
            ],
            (1000, 1000),
        )
        self.assertEqual(len(regions), 1)
        self.assertEqual(regions[0].bbox, (0.1, 0.2, 0.3, 0.4))
        self.assertEqual(regions[0].source, "paddle")


class GroundingCropTests(unittest.TestCase):
    def test_crop_illustrations_returns_picture_blocks_with_png_crop(self):
        image = Image.new("RGB", (400, 300), "white")
        ImageDraw.Draw(image).rectangle((40, 60, 200, 180), fill="black")
        region = grounding.IllustrationRegion((0.1, 0.2, 0.5, 0.6), description="Rysunek")
        blocks = grounding.crop_illustrations(image, [region], padding=0)

        self.assertEqual(len(blocks), 1)
        block = blocks[0]
        self.assertEqual(block.label, "Picture")
        self.assertTrue(block.skipped)
        self.assertEqual(block.bbox, [40.0, 60.0, 200.0, 180.0])
        self.assertAlmostEqual(block.width_percent, 40.0)
        self.assertEqual(block.description, "Rysunek")
        self.assertTrue(block.crop.startswith(b"\x89PNG"))

    def test_crop_filters_tiny_regions(self):
        image = Image.new("RGB", (100, 100), "white")
        tiny = grounding.IllustrationRegion((0.0, 0.0, 0.01, 0.01))
        self.assertEqual(grounding.crop_illustrations(image, [tiny], padding=0), [])


if __name__ == "__main__":
    unittest.main()
