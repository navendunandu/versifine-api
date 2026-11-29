from fastapi import APIRouter, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import conflict_as_409
from app.deps import CurrentUser, DbSession, ResourceId
from app.models import Category
from app.schemas import CategoryIn, CategoryOut

router = APIRouter(prefix="/categories", tags=["categories"])

DUPLICATE_NAME = "A category with this name already exists"


def _get_owned(db: Session, user_id: int, category_id: int) -> Category:
    category = db.scalar(
        select(Category).where(Category.id == category_id, Category.user_id == user_id)
    )
    if category is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Category not found")
    return category


@router.get("")
def list_categories(db: DbSession, user: CurrentUser) -> list[CategoryOut]:
    rows = db.scalars(
        select(Category).where(Category.user_id == user.id).order_by(func.lower(Category.name))
    )
    return [CategoryOut.model_validate(row) for row in rows]


@router.post("", status_code=status.HTTP_201_CREATED)
def create_category(body: CategoryIn, db: DbSession, user: CurrentUser) -> CategoryOut:
    category = Category(user_id=user.id, name=body.name)
    with conflict_as_409(db, DUPLICATE_NAME):
        db.add(category)
        db.commit()
    return CategoryOut.model_validate(category)


@router.patch("/{category_id}")
def rename_category(
    category_id: ResourceId, body: CategoryIn, db: DbSession, user: CurrentUser
) -> CategoryOut:
    category = _get_owned(db, user.id, category_id)
    with conflict_as_409(db, DUPLICATE_NAME):
        category.name = body.name
        db.commit()
    return CategoryOut.model_validate(category)


@router.delete("/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_category(category_id: ResourceId, db: DbSession, user: CurrentUser) -> None:
    category = _get_owned(db, user.id, category_id)
    with conflict_as_409(db, "Category is used by expenses"):
        db.delete(category)
        db.commit()
