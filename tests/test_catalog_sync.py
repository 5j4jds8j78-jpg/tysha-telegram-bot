"""The bot's catalog must match the WooCommerce demo it belongs to."""

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
IMPORTER = ROOT.parent / "wp_shop" / "demo" / "import.php"
sys.path.insert(0, str(ROOT / "tools"))


@pytest.mark.skipif(not IMPORTER.exists(), reason="wp_shop demo is not next to this project")
def test_catalog_matches_woocommerce_demo():
    from sync_catalog import parse_products

    parsed = {p["slug"]: p for p in parse_products(IMPORTER.read_text(encoding="utf-8"))}
    catalog = json.loads((ROOT / "data" / "catalog.json").read_text(encoding="utf-8"))
    ours = {p["slug"]: p for p in catalog["products"]}
    assert parsed.keys() == ours.keys()
    for slug, p in parsed.items():
        assert ours[slug]["price"] == p["price"], slug
        assert ours[slug]["name"] == p["name"]


def test_every_product_has_photo_and_tags():
    catalog = json.loads((ROOT / "data" / "catalog.json").read_text(encoding="utf-8"))
    for p in catalog["products"]:
        assert (ROOT / "data" / "images" / p["image"]).is_file(), p["slug"]
        assert p["keywords"] and p["traits"], p["slug"]
