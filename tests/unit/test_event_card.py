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
