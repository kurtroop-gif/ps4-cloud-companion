"""Shared account access policy."""

from fastapi import HTTPException

from server.services.plans import account_plan_status


async def is_banned(state, user_id):
    if user_id in state.settings.admin_ids:
        return False
    return await state.db.is_banned(user_id)


def ban_notice(settings):
    return ("🚫 Вы заблокированы администратором. Для уточнения причин обратитесь: "
            + (settings.admin_contact or "к администратору"))


async def require_access(state, user_id):
    if await is_banned(state, user_id):
        raise HTTPException(403, ban_notice(state.settings), headers={"Cache-Control": "no-store"})


async def set_ban(state, user_id, banned):
    if user_id in state.settings.admin_ids:
        return False
    async with state.user_locks[user_id]:
        return await state.db.set_ban(user_id, banned)


def account_info(state, row):
    if row is None:
        return None
    return {**dict(row), "role": "admin" if row["telegram_id"] in state.settings.admin_ids else account_plan_status(row).plan}


async def get_account(state, user_id):
    return account_info(state, await state.db.get_account(user_id))


async def list_accounts(state, *, limit, offset=0):
    rows = await state.db.list_accounts(limit, offset)
    return [account_info(state, row) for row in rows]
