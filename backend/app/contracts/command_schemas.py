from __future__ import annotations

from pydantic import BaseModel, Field

class CommandRequest(BaseModel):
    message: str = Field(min_length=1, max_length=4000)
