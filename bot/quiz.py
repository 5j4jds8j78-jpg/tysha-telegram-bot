"""'Підібрати чай': three questions -> a recommendation from the catalog.

Deterministic on purpose: the same answers always give the same tea, the owner can
predict and tune it by editing `traits` in data/tags.json, and it costs no API calls.
"""

from __future__ import annotations

from dataclasses import dataclass

from .knowledge import KnowledgeBase, Product


@dataclass(frozen=True)
class Question:
    key: str
    text: str
    options: tuple[tuple[str, tuple[str, ...]], ...]  # (button label, traits it stands for)


QUESTIONS = (
    Question(
        "time",
        "Коли ви найчастіше п’єте чай?",
        (("Зранку або вдень", ("day",)), ("Увечері, без кофеїну", ("evening",))),
    ),
    Question(
        "taste",
        "Який смак вам ближчий?",
        (
            ("Свіжий, трав’янистий", ("fresh",)),
            ("Насичений, терпкий", ("rich",)),
            ("Квітковий або ягідний", ("floral", "berry")),
        ),
    ),
    Question(
        "brew",
        "Як ви зазвичай заварюєте?",
        (
            ("Швидко, просто в чашці", ("quick",)),
            ("У чайнику, без поспіху", ("ritual",)),
            ("Хочу спробувати щось нове", ("unusual",)),
        ),
    ),
)


def _norm(s: str) -> str:
    return " ".join(s.lower().replace("'", "’").replace("ʼ", "’").split())


def option_traits(step: int, label: str) -> tuple[str, ...] | None:
    for text, traits in QUESTIONS[step].options:
        if _norm(text) == _norm(label):
            return traits
    return None


@dataclass
class Recommendation:
    main: Product
    alternative: Product | None
    accessory: Product | None

    def text(self) -> str:
        lines = [
            f"Вам підійде <b>{self.main.name}</b> — {self.main.price_short()}.",
            self.main.short,
        ]
        if self.alternative:
            lines.append(f"\nЯкщо захочеться іншого: <b>{self.alternative.name}</b> — {self.alternative.price_short()}.")
        if self.accessory:
            lines.append(f"До нього зручно взяти: <b>{self.accessory.name}</b> — {self.accessory.price_short()}.")
        return "\n".join(lines)


WEIGHTS = {"time": 3, "taste": 2, "brew": 1}


def recommend(kb: KnowledgeBase, answers: dict[str, tuple[str, ...]]) -> Recommendation:
    teas = [p for p in kb.products if p.category != "teaware"]
    if "evening" in answers.get("time", ()):
        teas = [p for p in teas if not p.caffeine]

    def score(p: Product) -> int:
        return sum(w for key, w in WEIGHTS.items() if set(answers.get(key, ())) & set(p.traits))

    ranked = sorted(teas, key=score, reverse=True)  # stable: catalog order breaks ties
    main = ranked[0]
    alternative = ranked[1] if len(ranked) > 1 else None

    brew = answers.get("brew", ())
    accessory_slug = None
    if "quick" in brew:
        accessory_slug = "tea-infuser-ball"
    elif "ritual" in brew:
        accessory_slug = "kyusu-snow-300" if main.category == "green-tea" else "teapot-dusk-600"
    accessory = kb.product(accessory_slug) if accessory_slug else None
    return Recommendation(main, alternative, accessory)
