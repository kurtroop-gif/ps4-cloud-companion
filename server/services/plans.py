from datetime import UTC, datetime
from typing import NamedTuple

from server.config import FREE_GAME_LIMIT


BETA_STATUS = "🎁 Ранний доступ (все функции открыты бесплатно)"


class PlanStatus(NamedTuple):
    plan: str
    pro_expires_at: str | None = None

    @property
    def detail(self):
        if self.pro_expires_at:
            date = datetime.fromisoformat(self.pro_expires_at).strftime("%d.%m.%Y %H:%M UTC")
            label = "до" if self.plan == "pro" else "Pro истёк"
            return f" · {label} {date}"
        return " · бессрочно" if self.plan == "pro" else ""


def account_plan_status(account, *, now=None):
    if account is None or account["plan"] != "pro":
        return PlanStatus("free")
    expires = account["pro_expires_at"]
    now = now if now is not None else datetime.now(UTC)
    return PlanStatus("free" if expires and datetime.fromisoformat(expires) <= now else "pro", expires)


async def plan_status(state, user_id):
    if user_id in state.settings.admin_ids:
        return PlanStatus("admin")
    if state.settings.beta_donate_mode:
        return PlanStatus("beta")
    return account_plan_status(await state.db.account_plan(user_id))


async def effective_plan(state, user_id):
    return (await plan_status(state, user_id)).plan


def game_limit(plan):
    return FREE_GAME_LIMIT if plan == "free" else -1


async def change_plan(state, user_id, plan):
    async with state.user_locks[user_id]:
        return await state.db.set_plan(user_id, plan)
