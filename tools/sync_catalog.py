"""Build data/catalog.json from the Tysha WooCommerce demo importer.

The WooCommerce demo (github.com/5j4jds8j78-jpg/tysha-woocommerce) keeps its products
in demo/import.php. This script reads that file with a few regular expressions (the
array layout there is regular and hand-written), merges the bot-only fields from
data/tags.json (search keywords, quiz traits) and writes data/catalog.json.

Usage:
    python tools/sync_catalog.py path/to/wp_shop/demo/import.php

In a real project the same JSON would come from the WooCommerce REST API
(GET /wp-json/wc/v3/products) on a schedule; the bot only needs the file.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent

CATEGORIES = {
    "green-tea": "Зелений чай",
    "black-tea": "Чорний чай",
    "herbal": "Трав’яні збори",
    "teaware": "Посуд і аксесуари",
}

_STR = r"'((?:[^'\\]|\\.)*)'"


def _field(block: str, key: str) -> str | None:
    m = re.search(r"'" + key + r"'\s*=>\s*" + _STR, block)
    return m.group(1).replace("\\'", "'") if m else None


def parse_products(php: str) -> list[dict]:
    start = php.index("$tysha_products = array(")
    end = php.index("$tysha_menu_order", start)
    body = php[start:end]
    blocks = re.split(r"\n\tarray\(\n", body)[1:]
    products = []
    for block in blocks:
        item = {
            "slug": _field(block, "slug"),
            "name": _field(block, "name"),
            "sku": _field(block, "sku"),
            "category": _field(block, "cat"),
            "image": _field(block, "image"),
            "alt": _field(block, "alt"),
            "short": _field(block, "short"),
            "description": _field(block, "desc"),
            "featured": "'featured' => true" in block,
        }
        attrs_m = re.search(r"'attrs'\s*=>\s*array\((.*?)\),\n", block)
        attrs = {}
        if attrs_m:
            for k, v in re.findall(_STR + r"\s*=>\s*" + _STR, attrs_m.group(1)):
                attrs[k] = v
        item["attributes"] = attrs

        variants = re.findall(r"array\(\s*" + _STR + r",\s*" + _STR + r",\s*[\d.]+\s*\)", block)
        if variants:
            item["variants"] = [{"label": label, "price": int(price)} for label, price in variants]
            item["price"] = min(v["price"] for v in item["variants"])
        else:
            regular = int(_field(block, "regular"))
            sale = _field(block, "sale")
            item["price"] = int(sale) if sale else regular
            if sale:
                item["regular_price"] = regular
        products.append(item)
    return products


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    php = Path(argv[1]).read_text(encoding="utf-8")
    products = parse_products(php)
    tags = json.loads((ROOT / "data" / "tags.json").read_text(encoding="utf-8"))
    for p in products:
        extra = tags.get(p["slug"], {})
        p["keywords"] = extra.get("keywords", [])
        p["traits"] = extra.get("traits", [])
        p["caffeine"] = extra.get("caffeine", p["category"] in ("green-tea", "black-tea"))
        p["category_name"] = CATEGORIES[p["category"]]
    missing = [p["slug"] for p in products if p["slug"] not in tags]
    if missing:
        print("warning: no tags for", ", ".join(missing))
    out = {"source": "tysha-woocommerce demo/import.php", "currency": "UAH", "categories": CATEGORIES, "products": products}
    (ROOT / "data" / "catalog.json").write_text(json.dumps(out, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"wrote {len(products)} products to data/catalog.json")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
