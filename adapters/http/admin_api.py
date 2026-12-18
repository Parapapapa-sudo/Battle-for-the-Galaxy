"""Admin API (этап 9): RBAC, модерация, конфигурация, контент, аналитика.

Аутентификация: заголовок X-Admin-Key (sha256 в БД). Все действия — в audit_log.
"""
import uuid
from collections.abc import AsyncIterator
from typing import Any, NoReturn

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import PlainTextResponse
from sqlalchemy.ext.asyncio import AsyncSession

from app import admin, stores
from app.db import session_factory, transactional
from app.models_game import AdminUser
from core.errors import DomainError

router = APIRouter(prefix="/admin", tags=["admin"])


async def _session() -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session


async def current_admin(  # noqa: B008 — Depends в аргументах (идиома FastAPI)
    x_admin_key: str = Header(default=""), session: AsyncSession = Depends(_session)
) -> AdminUser:
    if not x_admin_key:
        raise HTTPException(status_code=401, detail="X-Admin-Key required")
    try:
        return await admin.authenticate(session, x_admin_key)
    except DomainError as exc:
        raise HTTPException(status_code=401, detail=exc.message) from exc


def _guard(exc: DomainError) -> NoReturn:
    status = 403 if exc.code == "forbidden" else 400
    raise HTTPException(status_code=status, detail=exc.message) from exc


@router.get("/config/{key}")
async def get_config(key: str, adm: AdminUser = Depends(current_admin)) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            admin.require_role(adm, "admin")
            return {"key": key, "value": await stores.get_param(session, key)}
        except DomainError as exc:
            _guard(exc)


@router.get("/config-sections")
async def config_sections(adm: AdminUser = Depends(current_admin)) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return await admin.get_config_sections(session, adm)
        except DomainError as exc:
            _guard(exc)


@router.put("/config-sections/{section_id}")
async def config_section_save(
    section_id: str, body: dict[str, Any], adm: AdminUser = Depends(current_admin)
) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            values = body.get("values")
            if not isinstance(values, dict):
                raise HTTPException(status_code=400, detail="values: объект")
            return await admin.save_config_section(session, adm, section_id, values)
        except DomainError as exc:
            _guard(exc)


@router.put("/config/{key}")
async def put_config(
    key: str, body: dict[str, Any], adm: AdminUser = Depends(current_admin)
) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            if "value" not in body:
                raise HTTPException(status_code=400, detail="value: не заполнено")
            return await admin.set_config(session, adm, key, body.get("value"))
        except DomainError as exc:
            _guard(exc)


@router.post("/accounts/{account_id}/ban")
async def ban_account(
    account_id: uuid.UUID,
    body: dict[str, Any],
    adm: AdminUser = Depends(current_admin),
) -> dict[str, str]:
    async with session_factory() as session, transactional(session):
        try:
            hours = body.get("hours")
            if hours in ("", None):
                hours = None
            await admin.ban_account(
                session, adm, account_id, reason=str(body.get("reason", "нарушение")),
                hours=hours,
            )
            return {"status": "banned"}
        except DomainError as exc:
            _guard(exc)


@router.post("/accounts/{account_id}/unban")
async def unban_account(
    account_id: uuid.UUID, adm: AdminUser = Depends(current_admin)
) -> dict[str, str]:
    async with session_factory() as session, transactional(session):
        try:
            await admin.unban_account(session, adm, account_id)
            return {"status": "active"}
        except DomainError as exc:
            _guard(exc)


@router.post("/characters/{character_id}/effects")
async def apply_effect(
    character_id: uuid.UUID,
    body: dict[str, Any],
    adm: AdminUser = Depends(current_admin),
) -> dict[str, str]:
    async with session_factory() as session, transactional(session):
        try:
            effect_code = str(body.get("code", "")).strip()
            if not effect_code:
                raise HTTPException(status_code=400, detail="code: не заполнено")
            await admin.apply_effect(
                session, adm, character_id, effect_code,
                params=body.get("params"), duration_sec=body.get("duration_sec"),
            )
            return {"status": "applied"}
        except DomainError as exc:
            _guard(exc)


@router.get("/characters/{character_id}/history")
async def character_history(
    character_id: uuid.UUID, adm: AdminUser = Depends(current_admin)
) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return await admin.character_history(session, adm, character_id)
        except DomainError as exc:
            _guard(exc)


@router.get("/content")
async def content_list(adm: AdminUser = Depends(current_admin)) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return await admin.list_content(session, adm)
        except DomainError as exc:
            _guard(exc)


@router.post("/content/{kind}")
async def content_create(
    kind: str, body: dict[str, Any], adm: AdminUser = Depends(current_admin)
) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return await admin.create_content(session, adm, kind, body)
        except DomainError as exc:
            _guard(exc)


@router.put("/content/{kind}/{code}")
async def content_update(
    kind: str, code: str, body: dict[str, Any], adm: AdminUser = Depends(current_admin)
) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return await admin.update_content(session, adm, kind, code, body)
        except DomainError as exc:
            _guard(exc)


@router.delete("/content/{kind}/{code}")
async def content_delete(
    kind: str, code: str, adm: AdminUser = Depends(current_admin)
) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return await admin.delete_content(session, adm, kind, code)
        except DomainError as exc:
            _guard(exc)


@router.post("/content/{table}/{code}/status")
async def set_content_status(
    table: str, code: str, body: dict[str, Any],
    adm: AdminUser = Depends(current_admin),
) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            status = body.get("status")
            if not isinstance(status, str) or not status:
                raise HTTPException(status_code=400, detail="status: draft|published|archived")
            return await admin.set_content_status(
                session, adm, table, code, status
            )
        except DomainError as exc:
            _guard(exc)


@router.get("/items")
async def items_list(adm: AdminUser = Depends(current_admin)) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return await admin.list_items(session, adm)
        except DomainError as exc:
            _guard(exc)


@router.post("/items")
async def item_create(
    body: dict[str, Any], adm: AdminUser = Depends(current_admin)
) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return await admin.create_item(session, adm, body)
        except DomainError as exc:
            _guard(exc)


@router.put("/items/{code}")
async def item_update(
    code: str, body: dict[str, Any], adm: AdminUser = Depends(current_admin)
) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return await admin.update_item(session, adm, code, body)
        except DomainError as exc:
            _guard(exc)


@router.get("/analytics")
async def analytics(adm: AdminUser = Depends(current_admin)) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return await admin.analytics(session, adm)
        except DomainError as exc:
            _guard(exc)


@router.get("/server-load")
async def server_load(adm: AdminUser = Depends(current_admin)) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return await admin.server_load(session, adm)
        except DomainError as exc:
            _guard(exc)


@router.get("/ads-segment")
async def ads_segment(days: int = 30, adm: AdminUser = Depends(current_admin)) -> PlainTextResponse:
    """Сегмент для VK Рекламы: ссылки vk.com/id неактивных N дней (VK-привязка)."""
    from datetime import UTC, datetime, timedelta

    import sqlalchemy as sa

    from app.models_game import AccountIdentity, Character

    if not 1 <= days <= 365:
        raise HTTPException(status_code=400, detail="days: 1..365")
    cutoff = datetime.now(UTC) - timedelta(days=days)
    async with session_factory() as session, transactional(session):
        rows = (
            await session.scalars(
                sa.select(AccountIdentity.platform_user_id)
                .join(Character, Character.account_id == AccountIdentity.account_id)
                .where(
                    AccountIdentity.platform == "vk",
                    sa.or_(
                        Character.last_seen_at.is_(None),
                        Character.last_seen_at < cutoff,
                    ),
                )
                .distinct()
            )
        ).all()
    links = "\n".join(f"https://vk.com/id{uid}" for uid in rows)
    return PlainTextResponse(
        links + ("\n" if links else ""),
        media_type="text/plain; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="segment_{days}d.txt"'},
    )


@router.get("/system-pulse")
async def system_pulse(adm: AdminUser = Depends(current_admin)) -> dict[str, Any]:
    from app import health

    async with session_factory() as session, transactional(session):
        try:
            return await health.system_pulse(session, adm)
        except DomainError as exc:
            _guard(exc)


@router.get("/audit-log")
async def audit_log(adm: AdminUser = Depends(current_admin)) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return await admin.audit_log_view(session, adm)
        except DomainError as exc:
            _guard(exc)


@router.get("/health")
async def health_status(adm: AdminUser = Depends(current_admin)) -> dict[str, Any]:
    from app import health

    async with session_factory() as session, transactional(session):
        try:
            return await health.get_status(session, adm)
        except DomainError as exc:
            _guard(exc)


@router.post("/health/check")
async def health_check(
    body: dict[str, Any], adm: AdminUser = Depends(current_admin)
) -> dict[str, Any]:
    from app import health
    from app.config import get_settings

    async with session_factory() as session, transactional(session):
        try:
            return await health.run_checks(
                session, adm, get_settings(), target=str(body.get("target", "all"))
            )
        except DomainError as exc:
            _guard(exc)


@router.put("/health/schedule")
async def health_schedule(
    body: dict[str, Any], adm: AdminUser = Depends(current_admin)
) -> dict[str, Any]:
    from app import health

    async with session_factory() as session, transactional(session):
        try:
            return await health.set_interval(session, adm, int(body.get("interval_sec", 0)))
        except (DomainError, TypeError, ValueError) as exc:
            if isinstance(exc, DomainError):
                _guard(exc)
            raise HTTPException(status_code=400, detail="interval_sec: целое число") from exc


@router.post("/admins")
async def create_admin(
    body: dict[str, Any], adm: AdminUser = Depends(current_admin)
) -> dict[str, str]:
    """Создать администратора/модератора/контент-менеджера. Ключ показывается один раз."""
    async with session_factory() as session, transactional(session):
        try:
            login = str(body.get("login", "")).strip()
            role = str(body.get("role", "")).strip()
            api_key = await admin.create_admin(
                session, adm, login=login, role=role
            )
            return {"login": login, "api_key": api_key}
        except DomainError as exc:
            _guard(exc)


@router.get("/whoami")
async def whoami(adm: AdminUser = Depends(current_admin)) -> dict[str, Any]:
    return await admin.whoami(adm)


@router.get("/lookup")
async def lookup(
    name: str, adm: AdminUser = Depends(current_admin)
) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return {"results": await admin.lookup_character(session, adm, name)}
        except DomainError as exc:
            _guard(exc)


@router.get("/effects")
async def effects(adm: AdminUser = Depends(current_admin)) -> dict[str, Any]:
    async with session_factory() as session, transactional(session):
        try:
            return {"effects": await admin.list_effects(session, adm)}
        except DomainError as exc:
            _guard(exc)
