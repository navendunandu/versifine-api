import hashlib
import json
from math import ceil
from typing import Annotated

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Response, status
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.db import conflict_as_409
from app.deps import CurrentUser, DbSession, ResourceId
from app.models import Category, Expense
from app.schemas import (
    CategoryOut,
    CategorySuggestion,
    ExpenseCreate,
    ExpenseOut,
    ExpensePage,
    ExpenseQuery,
    ExpenseUpdate,
)
from app.services.categorizer import (
    CategorizerBusyError,
    CategorizerError,
    CategorizerTimeoutError,
    GeminiCategorizer,
    get_categorizer,
)

router = APIRouter(prefix="/expenses", tags=["expenses"])

CATEGORY_GONE = "Category was deleted by another request"

IdempotencyKey = Annotated[str | None, Header(min_length=1, max_length=255)]


def _get_owned(db: Session, user_id: int, expense_id: int) -> Expense:
    # A missing row and another user's row look the same, so ids cannot be probed.
    expense = db.scalar(select(Expense).where(Expense.id == expense_id, Expense.user_id == user_id))
    if expense is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Expense not found")
    return expense


def _check_category(db: Session, user_id: int, category_id: int | None) -> None:
    if category_id is None:
        return
    found = db.scalar(
        select(Category.id).where(Category.id == category_id, Category.user_id == user_id)
    )
    if found is None:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Unknown category_id")


def _body_hash(body: ExpenseCreate) -> str:
    canonical = {
        "amount": f"{body.amount:.2f}",  # 12.5 and 12.50 are the same request
        "description": body.description,
        "spent_on": body.spent_on.isoformat(),
        "category_id": body.category_id,
    }
    return hashlib.sha256(json.dumps(canonical, sort_keys=True).encode()).hexdigest()


@router.get("")
def list_expenses(
    query: Annotated[ExpenseQuery, Query()], db: DbSession, user: CurrentUser
) -> ExpensePage:
    where = [Expense.user_id == user.id]
    if query.category_id is not None:
        where.append(Expense.category_id == query.category_id)
    if query.uncategorized:
        where.append(Expense.category_id.is_(None))
    if query.date_from is not None:
        where.append(Expense.spent_on >= query.date_from)
    if query.date_to is not None:
        where.append(Expense.spent_on <= query.date_to)
    if query.min_amount is not None:
        where.append(Expense.amount >= query.min_amount)
    if query.max_amount is not None:
        where.append(Expense.amount <= query.max_amount)
    if query.q is not None:
        where.append(Expense.description.icontains(query.q, autoescape=True))

    # `sort` is a whitelist in the schema, so this attribute lookup is safe.
    column = getattr(Expense, query.sort.removeprefix("-"))
    # The id tiebreaker keeps rows with equal values from moving between pages.
    if query.sort.startswith("-"):
        order = (column.desc(), Expense.id.desc())
    else:
        order = (column.asc(), Expense.id.asc())

    total = db.scalar(select(func.count()).select_from(Expense).where(*where))
    rows = db.scalars(
        select(Expense)
        .where(*where)
        .order_by(*order)
        .limit(query.page_size)
        .offset((query.page - 1) * query.page_size)
    )
    return ExpensePage(
        items=[ExpenseOut.model_validate(row) for row in rows],
        total=total,
        page=query.page,
        page_size=query.page_size,
        pages=ceil(total / query.page_size),
    )


@router.post("", status_code=status.HTTP_201_CREATED)
def create_expense(
    body: ExpenseCreate,
    db: DbSession,
    user: CurrentUser,
    response: Response,
    idempotency_key: IdempotencyKey = None,
) -> ExpenseOut:
    body_hash = _body_hash(body) if idempotency_key else None

    # A replay is answered before validating the category, which may have
    # been changed or deleted since the original request succeeded.
    expense = _find_replay(db, user.id, idempotency_key, body_hash)
    if expense is None:
        _check_category(db, user.id, body.category_id)
        with conflict_as_409(db, CATEGORY_GONE):
            expense = db.scalar(
                insert(Expense)
                .values(
                    user_id=user.id,
                    idempotency_key=idempotency_key,
                    idempotency_hash=body_hash,
                    **body.model_dump(),
                )
                .on_conflict_do_nothing(index_elements=["user_id", "idempotency_key"])
                .returning(Expense)
            )
            db.commit()
        if expense is None:
            # A concurrent request with the same key won the insert.
            expense = _find_replay(db, user.id, idempotency_key, body_hash)
            if expense is None:
                raise HTTPException(status.HTTP_409_CONFLICT, "Please retry the request")
            response.headers["Idempotent-Replayed"] = "true"
    else:
        response.headers["Idempotent-Replayed"] = "true"

    response.headers["Location"] = f"/expenses/{expense.id}"
    return ExpenseOut.model_validate(expense)


def _find_replay(
    db: Session, user_id: int, key: str | None, body_hash: str | None
) -> Expense | None:
    if key is None:
        return None
    expense = db.scalar(
        select(Expense).where(Expense.user_id == user_id, Expense.idempotency_key == key)
    )
    if expense is not None and expense.idempotency_hash != body_hash:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Idempotency-Key was already used with a different body"
        )
    return expense


@router.get("/{expense_id}")
def get_expense(expense_id: ResourceId, db: DbSession, user: CurrentUser) -> ExpenseOut:
    return ExpenseOut.model_validate(_get_owned(db, user.id, expense_id))


@router.patch("/{expense_id}")
def update_expense(
    expense_id: ResourceId, body: ExpenseUpdate, db: DbSession, user: CurrentUser
) -> ExpenseOut:
    expense = _get_owned(db, user.id, expense_id)
    changes = body.model_dump(exclude_unset=True)
    _check_category(db, user.id, changes.get("category_id"))
    with conflict_as_409(db, CATEGORY_GONE):
        for field, value in changes.items():
            setattr(expense, field, value)
        db.commit()
    return ExpenseOut.model_validate(expense)


@router.delete("/{expense_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_expense(expense_id: ResourceId, db: DbSession, user: CurrentUser) -> None:
    db.delete(_get_owned(db, user.id, expense_id))
    db.commit()


@router.post("/{expense_id}/suggest-category")
def suggest_category(
    expense_id: ResourceId,
    db: DbSession,
    user: CurrentUser,
    categorizer: Annotated[GeminiCategorizer, Depends(get_categorizer)],
) -> CategorySuggestion:
    """Suggest one of the user's categories. Nothing is saved; apply it with PATCH."""
    description = _get_owned(db, user.id, expense_id).description
    categories = [
        CategoryOut.model_validate(row)
        for row in db.scalars(
            select(Category).where(Category.user_id == user.id).order_by(func.lower(Category.name))
        )
    ]
    # End the read before the slow call, so it does not hold a pooled connection.
    db.rollback()

    category = None
    if categories:
        try:
            index = categorizer.suggest(description, [c.name for c in categories])
        except CategorizerTimeoutError as exc:
            raise HTTPException(
                status.HTTP_504_GATEWAY_TIMEOUT, "The category service timed out"
            ) from exc
        except CategorizerBusyError as exc:
            raise HTTPException(
                status.HTTP_503_SERVICE_UNAVAILABLE, "The category service is busy, try again later"
            ) from exc
        except CategorizerError as exc:
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "The category service failed") from exc
        if index is not None:
            category = categories[index]
    return CategorySuggestion(expense_id=expense_id, category=category)
