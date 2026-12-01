from bot.assistant import REFUSAL, Assistant, sanitize_html
from bot.llm import LLMError
from conftest import FakeLLM


def test_offtopic_is_refused_without_calling_the_api(kb):
    llm = FakeLLM("should not be used")
    r = Assistant(kb, llm).answer("Напиши вірш про котів")
    assert r.source == "refusal" and r.text == REFUSAL and r.offer_human
    assert llm.calls == []


def test_ai_no_answer_becomes_refusal(kb):
    r = Assistant(kb, FakeLLM("NO_ANSWER")).answer("Чи є у вас знижки на чайники?")
    assert r.source == "refusal"


def test_ai_answer_with_product_cards(kb):
    llm = FakeLLM("Раджу <b>Ромашку цілими квітами</b> — 150 ₴, без кофеїну.\nТОВАРИ: chamomile-whole-flowers")
    r = Assistant(kb, llm).answer("щось на вечір без кофеїну")
    assert r.source == "ai"
    assert "ТОВАРИ" not in r.text
    assert [p.slug for p in r.products] == ["chamomile-whole-flowers"]
    # the prompt carries only retrieved facts, and the shop rules
    system, messages = llm.calls[0]
    assert "NO_ANSWER" in system
    assert "Ромашка цілими квітами" in messages[0]["content"]


def test_invented_price_is_rejected(kb):
    llm = FakeLLM("Матча церемоніальна зараз коштує 50 грн.\nТОВАРИ: matcha-ceremonial")
    r = Assistant(kb, llm).answer("скільки коштує матча?")
    assert r.source == "offline"
    assert "50 грн" not in r.text and "460" in r.text


def test_slug_outside_context_is_ignored(kb):
    llm = FakeLLM("Ось бергамот — 240 ₴.\nТОВАРИ: black-tea-bergamot, made-up-tea")
    r = Assistant(kb, llm).answer("чорний чай з бергамотом")
    assert [p.slug for p in r.products] == ["black-tea-bergamot"]


def test_api_failure_falls_back_to_offline(kb):
    r = Assistant(kb, FakeLLM(error=LLMError("HTTP 529"))).answer("Скільки коштує доставка?")
    assert r.source == "offline" and "80 ₴" in r.text


def test_offline_mode_answers_from_faq(kb):
    r = Assistant(kb, None).answer("Як можна оплатити?")
    assert "WayForPay" in r.text


def test_follow_up_uses_previous_question(kb):
    r = Assistant(kb, None).answer("а скільки він коштує?", previous_question="чайник Сутінки")
    assert "1150 ₴" in r.text


def test_greeting_and_thanks(kb):
    a = Assistant(kb, FakeLLM("x"))
    assert a.answer("Привіт!").source == "smalltalk"
    assert a.answer("дякую").source == "smalltalk"


def test_sanitize_html_keeps_only_bold():
    assert sanitize_html("<b>Чай</b> <script>x</script> & **ок**") == "<b>Чай</b> &lt;script&gt;x&lt;/script&gt; &amp; ок"
    assert sanitize_html("<b>незакритий") == "незакритий"
