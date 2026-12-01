"""Shop knowledge base: catalog + FAQ, with a small keyword retriever.

No embeddings and no external services: a catalog of a small shop (tens to a few
hundred items) is searched well enough by stemmed keywords with IDF weights, and the
result is predictable, testable and free. The retriever picks the few items that go
into the Claude prompt, so the model only sees facts that exist in the shop.
"""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from pathlib import Path

from .config import DATA_DIR

APOSTROPHES = str.maketrans({"’": "'", "ʼ": "'", "`": "'", "‘": "'"})

STOPWORDS = {
    "чай", "чаю", "чаї", "чаї", "чаєм", "чая", "у", "в", "і", "й", "та", "на", "з", "із", "зі", "для", "а", "що",
    "як", "це", "є", "мені", "мене", "я", "хочу", "хотів", "хотіла", "б", "би", "порадьте", "підкажіть",
    "порадь", "підкажи", "будь", "ласка", "який", "яка", "яке", "які", "ви", "вас", "у вас", "чи", "можна",
    "щось", "якийсь", "не", "так", "до", "по", "про", "від", "есть", "мне", "the", "a", "and", "or", "of",
    "добрий", "день", "привіт", "вечір", "доброго", "дякую", "скільки", "коштує", "ціна", "ціну", "буде",
    "мати", "маєте", "є", "ще", "дуже", "там", "тут", "ось", "він", "вона", "воно", "вони", "мій", "моя",
    "якщо", "замовлення", "замовити", "замовлю", "замовляю", "оформити", "оформлю", "купити", "куплю", "магазин",
    "магазині", "вашому", "ваш", "ваша", "ваші", "нас", "нам",
}
# "вечір" is a stopword only as a greeting; the evening intent is detected separately.

ENDINGS = sorted(
    [
        "ями", "ами", "ові", "еві", "ого", "ому", "ими", "іми", "ій", "ий", "ої", "ою", "ею", "ів", "ам", "ям",
        "ах", "ях", "ом", "ем", "им", "ім", "ти", "ть", "ться", "а", "я", "у", "ю", "і", "и", "е", "о", "ї",
        "є", "ь",
    ],
    key=len,
    reverse=True,
)

NO_CAFFEINE = re.compile(r"без\s*кофе[їі]н|без\s*теїн|decaf|на ніч|перед сном|ввечері|увечері|вечірн")
WITH_CAFFEINE = re.compile(r"бадьор|взбадр|зранку|вранці|енерг|з кофе[їі]н")
PRICE_CAP = re.compile(
    r"(?:до|дешевше|не дорожче|не більше|в межах)\s*(\d{2,5})\s*(?:₴|грн|гривень|гривні)"
    r"|(?:дешевше|не дорожче)\s*(?:за\s*)?(\d{2,5})"
)


def normalize(text: str) -> str:
    return text.lower().translate(APOSTROPHES).replace("ё", "е")


def stem(token: str) -> str:
    for end in ENDINGS:
        if token.endswith(end) and len(token) - len(end) >= 3:
            return token[: -len(end)]
    return token


def tokens(text: str) -> list[str]:
    words = re.findall(r"[a-zа-яіїєґ0-9']+", normalize(text))
    # Numbers are left out: "200" in a question is a budget, in a product it is grams.
    return [stem(w.strip("'")) for w in words if w.strip("'") and w not in STOPWORDS and not w.isdigit()]


@dataclass
class Product:
    slug: str
    name: str
    category: str
    category_name: str
    price: int
    short: str
    description: str
    image: str
    alt: str
    attributes: dict[str, str]
    keywords: list[str]
    traits: list[str]
    caffeine: bool
    featured: bool = False
    regular_price: int | None = None
    variants: list[dict] | None = None

    def price_text(self) -> str:
        if self.variants:
            return " / ".join(f"{v['label']} — {v['price']} ₴" for v in self.variants)
        if self.regular_price:
            return f"{self.price} ₴ (замість {self.regular_price} ₴)"
        return f"{self.price} ₴"

    def price_short(self) -> str:
        """For running text: "від 220 ₴ (50 г)" reads better than the full variant list."""
        if self.variants:
            v = min(self.variants, key=lambda x: x["price"])
            return f"від {v['price']} ₴ ({v['label']})"
        return self.price_text()

    def prices(self) -> set[int]:
        found = {self.price}
        if self.regular_price:
            found.add(self.regular_price)
        for v in self.variants or []:
            found.add(v["price"])
        return found

    def fact_sheet(self) -> str:
        attrs = "; ".join(f"{k}: {v}" for k, v in self.attributes.items())
        return (
            f"[{self.slug}] {self.name} — {self.category_name}. Ціна: {self.price_text()}. "
            f"{self.short} {self.description} {attrs}. Кофеїн: {'так' if self.caffeine else 'ні'}."
        )


@dataclass
class FaqEntry:
    id: str
    topic: str
    question: str
    answer: str
    keywords: list[str]


@dataclass
class Hit:
    kind: str  # "product" | "faq"
    item: Product | FaqEntry
    score: float


@dataclass
class _Doc:
    kind: str
    item: Product | FaqEntry
    fields: list[tuple[set[str], float]] = field(default_factory=list)
    phrases: list[str] = field(default_factory=list)


class KnowledgeBase:
    def __init__(self, catalog: dict, faq: dict):
        self.categories: dict[str, str] = catalog["categories"]
        self.products = [Product(**{k: p.get(k) for k in Product.__dataclass_fields__ if k in p}) for p in catalog["products"]]
        self.shop: dict = faq["shop"]
        self.faq = [FaqEntry(**e) for e in faq["entries"]]
        self._docs = [self._product_doc(p) for p in self.products] + [self._faq_doc(f) for f in self.faq]
        df: dict[str, int] = {}
        for doc in self._docs:
            for term in set().union(*(f for f, _ in doc.fields)):
                df[term] = df.get(term, 0) + 1
        n = len(self._docs)
        self._idf = {t: math.log(1 + n / c) for t, c in df.items()}
        self._max_idf = max(self._idf.values())

    @classmethod
    def load(cls, data_dir: Path = DATA_DIR) -> "KnowledgeBase":
        catalog = json.loads((data_dir / "catalog.json").read_text(encoding="utf-8"))
        faq = json.loads((data_dir / "faq.json").read_text(encoding="utf-8"))
        return cls(catalog, faq)

    # -- index -------------------------------------------------------------------------
    @staticmethod
    def _product_doc(p: Product) -> _Doc:
        attrs = " ".join(f"{k} {v}" for k, v in p.attributes.items())
        return _Doc(
            "product",
            p,
            [
                (set(tokens(p.name)), 3.0),
                (set(tokens(" ".join(p.keywords))), 2.0),
                (set(tokens(p.category_name)), 1.5),
                (set(tokens(f"{p.short} {p.description} {attrs}")), 1.0),
            ],
            [normalize(k) for k in p.keywords if " " in k],
        )

    @staticmethod
    def _faq_doc(f: FaqEntry) -> _Doc:
        return _Doc(
            "faq",
            f,
            [
                (set(tokens(" ".join(f.keywords))), 2.5),
                (set(tokens(f.question)), 2.0),
                (set(tokens(f.topic)), 1.5),
                (set(tokens(f.answer)), 0.5),
            ],
            [normalize(k) for k in f.keywords if " " in k],
        )

    # -- search ------------------------------------------------------------------------
    def _term_score(self, term: str, doc: _Doc) -> float:
        best = 0.0
        idf = self._idf.get(term, self._max_idf)
        for field_terms, weight in doc.fields:
            if term in field_terms:
                best = max(best, idf * weight)
            elif len(term) >= 4:
                for t in field_terms:
                    if len(t) >= 4 and (t.startswith(term) or term.startswith(t)):
                        best = max(best, 0.6 * self._idf.get(t, idf) * weight)
                        break
        return best

    def search(self, query: str, limit: int = 5, kind: str | None = None) -> list[Hit]:
        q_norm = normalize(query)
        q_terms = list(dict.fromkeys(tokens(query)))
        no_caffeine = bool(NO_CAFFEINE.search(q_norm))
        cap_match = PRICE_CAP.search(q_norm)
        price_cap = int(cap_match.group(1) or cap_match.group(2)) if cap_match else None
        hits: list[Hit] = []
        for doc in self._docs:
            if kind and doc.kind != kind:
                continue
            score = sum(self._term_score(t, doc) for t in q_terms)
            score += sum(2.0 for ph in doc.phrases if ph in q_norm)
            if doc.kind == "product":
                p: Product = doc.item  # type: ignore[assignment]
                if no_caffeine:
                    if p.caffeine:
                        continue
                    if p.category == "herbal":
                        score += 2.0
                if price_cap is not None:
                    if p.price > price_cap:
                        continue
                    score += 1.0 if p.category == "teaware" else 3.0
            if score > 0:
                hits.append(Hit(doc.kind, doc.item, score))
        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:limit]

    # -- helpers -----------------------------------------------------------------------
    def product(self, slug: str) -> Product | None:
        return next((p for p in self.products if p.slug == slug), None)

    def by_category(self, category: str) -> list[Product]:
        return [p for p in self.products if p.category == category]

    def faq_entry(self, entry_id: str) -> FaqEntry | None:
        return next((f for f in self.faq if f.id == entry_id), None)

    def allowed_prices(self) -> set[int]:
        """Every money amount the bot may mention: product prices and delivery numbers."""
        amounts: set[int] = set()
        for p in self.products:
            amounts |= p.prices()
        for f in self.faq:
            amounts |= {int(x) for x in re.findall(r"(\d+)\s*₴", f.answer)}
        return amounts

    def delivery_text(self) -> str:
        ids = ["delivery_price", "delivery_time", "pickup", "payment"]
        return "\n\n".join(self.faq_entry(i).answer for i in ids if self.faq_entry(i))
