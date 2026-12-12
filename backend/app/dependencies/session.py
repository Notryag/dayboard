from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.session import get_session

SessionDep = Annotated[AsyncSession, Depends(get_session)]


async def get_write_session(session: SessionDep) -> AsyncIterator[AsyncSession]:
    try:
        yield session
        await session.commit()
    except BaseException:
        await session.rollback()
        raise


# Surface commit failures before FastAPI sends a successful response.
WriteSessionDep = Annotated[AsyncSession, Depends(get_write_session, scope="function")]
