"""Адаптивная сложность: шаги, капы, множитель (ТЗ)."""
from core.adaptive import AdaptiveRules, clamp_offset, multiplier, on_death, on_kill

RULES = AdaptiveRules()  # шаг 2.5, кап ±20, восстановление /2, усиление /5


def test_death_steps_down_and_caps_at_minus_20():
    assert on_death(0, RULES) == -2.5
    assert on_death(-7.5, RULES) == -10
    assert on_death(-19, RULES) == -20  # не ниже -cap
    assert on_death(-20, RULES) == -20


def test_recovery_every_two_kills_below_zero():
    assert on_kill(-10, 1, RULES) == -10  # нечётное убийство — без шага
    assert on_kill(-10, 2, RULES) == -7.5
    assert on_kill(-2.5, 4, RULES) == 0  # восстановление до нуля


def test_empower_every_five_kills_above_zero():
    assert on_kill(0, 2, RULES) == 0  # выше нуля шаг только за 5 убийств
    assert on_kill(0, 5, RULES) == 2.5
    assert on_kill(10, 9, RULES) == 10
    assert on_kill(10, 10, RULES) == 12.5
    assert on_kill(19, 15, RULES) == 20  # не выше +cap
    assert on_kill(20, 20, RULES) == 20


def test_clamp_and_multiplier():
    assert clamp_offset(25, 20) == 20
    assert clamp_offset(-25, 20) == -20
    assert multiplier(0) == 1
    assert round(multiplier(-7.5), 3) == 0.925
    assert multiplier(20) == 1.2
