from typing import Annotated

from fastapi import Depends, HTTPException, Path, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import User
from app.schemas import MAX_ID
from app.security import read_access_token

DbSession = Annotated[Session, Depends(get_db)]
ResourceId = Annotated[int, Path(ge=1, le=MAX_ID)]

_bearer = OAuth2PasswordBearer(tokenUrl="/auth/login")


def get_current_user(db: DbSession, token: Annotated[str, Depends(_bearer)]) -> User:
    user_id = read_access_token(token)
    user = db.get(User, user_id) if user_id is not None else None
    if user is None:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


CurrentUser = Annotated[User, Depends(get_current_user)]
