from server.config import FREE_GAME_LIMIT


async def effective_plan(state, user_id):
    if user_id in state.settings.admin_ids:
        return "admin"
    return await state.db.user_plan(user_id)


def game_limit(plan):
    return FREE_GAME_LIMIT if plan == "free" else -1


async def change_plan(state, user_id, plan):
    async with state.user_locks[user_id]:
        return await state.db.set_plan(user_id, plan)
