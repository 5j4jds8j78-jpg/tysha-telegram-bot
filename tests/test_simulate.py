from bot.simulate import SCENARIOS, run


def test_all_scenarios_run_offline():
    for name, steps in SCENARIOS.items():
        events, admin = run(name, steps)
        assert any(e.who == "bot" for e in events), name
    events, admin = run("lead", SCENARIOS["lead"])
    assert any("Нова заявка" in e.text for e in admin)
    assert any("Менеджер «Тиші»" in e.text for e in events)
