from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select

from app.db import conflict_as_409
from app.deps import DbSession
from app.models import Category, User
from app.schemas import Token, UserCreate, UserOut
from app.security import create_access_token, hash_password, verify_password

router = APIRouter(prefix="/auth", tags=["auth"])

DEFAULT_CATEGORIES = (
    "Food",
    "Transport",
    "Housing",
    "Utilities",
    "Health",
    "Entertainment",
    "Shopping",
    "Other",
)


@router.post("/register", status_code=status.HTTP_201_CREATED)
def register(body: UserCreate, db: DbSession) -> UserOut:
    user = User(email=body.email, password_hash=hash_password(body.password))
    with conflict_as_409(db, "Email already registered"):
        db.add(user)
        db.flush()
        db.add_all(Category(user_id=user.id, name=name) for name in DEFAULT_CATEGORIES)
        db.commit()
    return UserOut.model_validate(user)


@router.post("/login")
def login(form: Annotated[OAuth2PasswordRequestForm, Depends()], db: DbSession) -> Token:
    # The OAuth2 form calls the field "username"; here it holds the email.
    email = form.username.strip().lower()
    user = None
    if "\x00" not in email:
        user = db.scalar(select(User).where(User.email == email))
    if not verify_password(form.password, user.password_hash if user else None):
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED,
            "Incorrect email or password",
            headers={"WWW-Authenticate": "Bearer"},
        )
    token, expires_in = create_access_token(user.id)
    return Token(access_token=token, expires_in=expires_in)
