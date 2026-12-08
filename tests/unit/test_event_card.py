"""Карточка события: исход без повтора названия/описания (ТЗ)."""
import uuid
from datetime import UTC, datetime

from app.expeditions import describe_event
from app.models_game import ExpeditionEvent

SNAPSHOT = {
    "code": "distress_signal",
    "name": "Сигнал бедствия",
    "description": "Кто-то просит помощи на границе сектора.",
    "kind": "interactive",
    "danger_min": 3,
    "danger_max": 6,
    "script": {},
}


def _event(status: str, resolution: dict[str, object]) -> ExpeditionEvent:
    return ExpeditionEvent(
        id=uuid.uuid4(),
        expedition_id=uuid.uuid4(),
        event_template_id=uuid.uuid4(),
        seq=0,
        snapshot=dict(SNAPSHOT),
        status=status,
        resolution=resolution,
        resolved_at=datetime.now(UTC) if status == "resolved" else None,
    )


RESOLVED = {
    "outcome": {"message": "Вы прилетели и ничего не обнаружили.", "polarity": "neutral"},
    "effects": [],
    "game_result": "done",
}


def test_header_shown_on_first_display():
    text = describe_event(_event("offered", {}), lang="ru")
    assert "Сигнал бедствия" in text
    assert "Кто-то просит помощи" in text


def test_header_omitted_in_action_response():
    """Ответ на действие игрока: только исход, без повтора шапки события (ТЗ)."""
    text = describe_event(_event("resolved", dict(RESOLVED)), lang="ru", header=False)
    assert "Сигнал бедствия" not in text
    assert "Кто-то просит помощи" not in text
    assert "ничего не обнаружили" in text


def test_header_kept_when_requested():
    text = describe_event(_event("resolved", dict(RESOLVED)), lang="ru", header=True)
    assert "Сигнал бедствия" in text
    assert "ничего не обнаружили" in text


AMBUSH_SNAPSHOT = {
    "code": "pirate_ambush",
    "name": "Засада пиратов",
    "description": "Скиттеры пиратов перехватывают ваш курс.",
    "kind": "interactive",
    "danger_min": 4,
    "danger_max": 8,
    "script": {
        "choices": [
            {"key": "1", "text": "Принять бой",
             "outcome": {"battle": {"enemy": "pirate_scout"}}},
            {"key": "2", "text": "Проскочить",
             "outcome": {"evade": {"enemy": "pirate_scout"}}},
        ]
    },
}


def _ambush(status: str, resolution: dict[str, object]) -> ExpeditionEvent:
    return ExpeditionEvent(
        id=uuid.uuid4(),
        expedition_id=uuid.uuid4(),
        event_template_id=uuid.uuid4(),
        seq=0,
        snapshot=dict(AMBUSH_SNAPSHOT),
        status=status,
        resolution=resolution,
    )


def test_ambush_masks_enemy_before_battle():
    """Засада: до принятия боя — общий шаблон без названия фракции (ТЗ)."""
    text = describe_event(_ambush("offered", {}), lang="ru")
    assert "Вражеский корабль" in text
    assert "туманности" in text
    assert "Засада пиратов" not in text
    assert "пират" not in text.lower()


def test_ambush_shows_real_name_after_resolution():
    text = describe_event(_ambush("resolved", dict(RESOLVED)), lang="ru", header=True)
    assert "Засада пиратов" in text


def test_random_tip_splits_multiline_entries(monkeypatch):
    """Элемент списка с переносами строк — пул отдельных подсказок (ТЗ)."""
    import asyncio
    from typing import Any

    from app import stores as stores_mod
    from app import tips

    async def fake_get_param(session: Any, key: str, default: Any = None) -> Any:
        if key == "tips.enabled":
            return 1
        if key == "tips.list":
            return ["Совет один.\n\nСовет два.\n\nСовет три."]
        return default

    monkeypatch.setattr(stores_mod, "get_param", fake_get_param)
    dummy: Any = None  # фейк не трогает сессию
    seen = {asyncio.run(tips.random_tip(dummy)) for _ in range(60)}
    assert seen == {"Совет один.", "Совет два.", "Совет три."}
