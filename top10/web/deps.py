"""FastAPI dependencies shared by the website and the internal API."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Annotated

from fastapi import Depends
from sqlalchemy.orm import Session

from top10.db import get_sessionmaker
from top10.settings import Settings, get_settings


def get_db() -> Iterator[Session]:
    session = get_sessionmaker(get_settings().database_url)()
    try:
        yield session
    finally:
        session.close()


DB = Annotated[Session, Depends(get_db)]
Conf = Annotated[Settings, Depends(get_settings)]
