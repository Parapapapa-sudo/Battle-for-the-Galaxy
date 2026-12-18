"""Реферальная система (0081): пригласил друга — оба получают 7 дней подписки.

Код приглашения — короткий идентификатор персонажа пригласившего. Друг
открывает мини-апп по ссылке с #ref=КОД (или вводит «реф КОД» в боте) —
награды начисляются при первом персонаже аккаунта, один раз на аккаунт,
лимит приглашений на пригласившего (referral.max_invites).
"""
import uuid
from typing import Any

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from app import stores
from app.models_game import Account, Character
from core.errors import DomainError

REWARD_KIND = "sub_7"


def invite_code(character: Character) -> str:
    """Персональный код приглашения — полный hex id персонажа (обратим)."""
    return character.id.hex.upper()


async def my_link(session: AsyncSession, character: Character) -> str | None:
    """Ссылка-приглашение в мини-апп (нужен vk_app_id)."""
    from app.config import get_settings

    app_id = get_settings().vk_app_id
    if not app_id:
        return None
    return f"https://vk.com/app{app_id}#ref={invite_code(character)}"


async def _invites_count(session: AsyncSession, code: str) -> int:
    return int(
        await session.scalar(
            sa.select(sa.func.count())
            .select_from(Account)
            .where(Account.referral["invited_by"].astext == code)
        )
        or 0
    )


async def claim(session: AsyncSession, character: Character, code: str) -> dict[str, Any]:
    """Привязать реферала: обе стороны получают 7 дней подписки."""
    if str(await stores.get_param(session, "referral.enabled", "true")).lower() != "true":
        raise DomainError("referral_off", "Реферальная программа сейчас недоступна.")
    code = code.strip().upper()
    if code == invite_code(character):
        raise DomainError("self_ref", "Нельзя пригласить самого себя.")
    account = await session.get(Account, character.account_id)
    assert account is not None
    if (account.referral or {}).get("rewarded"):
        raise DomainError("already_referred", "Этот аккаунт уже участвовал в рефералке.")

    # пригласивший: ищем персонажа по коду
    try:
        inviter_char_id = uuid.UUID(hex=code.lower())
    except ValueError:
        inviter_char_id = None
    inviter = (
        await session.get(Character, inviter_char_id)
        if inviter_char_id is not None
        else None
    )
    if inviter is None or inviter.account_id == character.account_id:
        raise DomainError("bad_code", "Код приглашения не найден.")
    max_invites = int(await stores.get_param(session, "referral.max_invites", 20))
    if await _invites_count(session, code) >= max_invites:
        raise DomainError("limit", "У этого кода исчерпан лимит приглашений.")

    # награды: подписка 7 дней обеим сторонам (продление, если активна)
    from app import market as market_app

    await market_app.grant_subscription(session, inviter, REWARD_KIND, extend=True)
    await market_app.grant_subscription(session, character, REWARD_KIND, extend=True)

    account.referral = {"invited_by": code, "rewarded": True}
    await stores.add_outbox(
        session,
        character_id=character.id,
        text=(
            "🎁 Реферальная награда: 7 дней подписки активированы! "
            f"Пригласивший: капитан {inviter.name} — тоже получил подписку."
        ),
    )
    await stores.add_outbox(
        session,
        character_id=inviter.id,
        text=(
            f"🎁 Капитан {character.name} принял ваше приглашение! "
            "Обе стороны получают 7 дней подписки."
        ),
    )
    await session.flush()
    return {"inviter": inviter.name}


async def status(session: AsyncSession, character: Character) -> dict[str, Any]:
    code = invite_code(character)
    account = await session.get(Account, character.account_id)
    return {
        "code": code,
        "link": await my_link(session, character),
        "invited": bool((account.referral or {}).get("rewarded")) if account else False,
        "invites": await _invites_count(session, code),
        "max_invites": int(await stores.get_param(session, "referral.max_invites", 20)),
    }
