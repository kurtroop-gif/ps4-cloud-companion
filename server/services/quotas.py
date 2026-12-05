from server.config import MAX_UPLOAD_SIZE, USER_QUOTA


async def remaining_upload(db, user_id, plan):
    return USER_QUOTA - await db.usage(user_id) if plan == "free" else MAX_UPLOAD_SIZE
