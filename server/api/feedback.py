from typing import Annotated

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, StringConstraints

from server.services.feedback import (
    FEEDBACK_INTERVAL,
    RATE_NOTICE,
    UNAVAILABLE,
    FeedbackRateLimited,
    FeedbackUnavailable,
    submit_feedback,
)
from server.web.auth import WebUser

router = APIRouter()


class FeedbackInput(BaseModel):
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=3000)]


@router.post("/api/v1/feedback", status_code=204)
@router.post("/dashboard/api/feedback", status_code=204, include_in_schema=False)
async def feedback(request: Request, user_id: WebUser, payload: FeedbackInput):
    try:
        await submit_feedback(request.app.state, user_id, text=payload.text)
    except FeedbackRateLimited:
        raise HTTPException(429, RATE_NOTICE, headers={"Retry-After": str(FEEDBACK_INTERVAL)}) from None
    except FeedbackUnavailable:
        raise HTTPException(503, UNAVAILABLE) from None
