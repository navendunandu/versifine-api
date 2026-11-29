from datetime import date
from decimal import Decimal
from typing import Annotated

from fastapi import APIRouter, Query
from sqlalchemy import and_, extract, func, select

from app.deps import CurrentUser, DbSession
from app.models import Category, Expense
from app.schemas import CategoryTotal, DateRange, MonthlyTotal

router = APIRouter(prefix="/summaries", tags=["summaries"])


@router.get("/monthly")
def monthly_summary(
    year: Annotated[int, Query(ge=1900, le=2100)], db: DbSession, user: CurrentUser
) -> list[MonthlyTotal]:
    """Spending per month. Months with no expenses are returned as zero."""
    # generate_series supplies all twelve months; the LEFT JOIN keeps the empty ones.
    months = func.generate_series(1, 12).table_valued("month").render_derived(name="months")
    month = months.c.month
    total = func.coalesce(func.sum(Expense.amount), Decimal("0.00"))
    rows = db.execute(
        select(month, total.label("total"), func.count(Expense.id).label("count"))
        .select_from(months)
        .outerjoin(
            Expense,
            and_(
                Expense.user_id == user.id,
                # A plain range, rather than extract(year ...), so the index can be used.
                Expense.spent_on >= date(year, 1, 1),
                Expense.spent_on <= date(year, 12, 31),
                extract("month", Expense.spent_on) == month,
            ),
        )
        .group_by(month)
        .order_by(month)
    )
    return [
        MonthlyTotal(month=f"{year}-{row.month:02d}", total=row.total, count=row.count)
        for row in rows
    ]


@router.get("/categories")
def category_summary(
    period: Annotated[DateRange, Query()], db: DbSession, user: CurrentUser
) -> list[CategoryTotal]:
    """Spending per category, largest first, with each one's share of the total."""
    where = [Expense.user_id == user.id]
    if period.date_from is not None:
        where.append(Expense.spent_on >= period.date_from)
    if period.date_to is not None:
        where.append(Expense.spent_on <= period.date_to)

    total = func.sum(Expense.amount)
    # The window runs after GROUP BY, so it sums the group totals.
    share = func.round(100 * total / func.sum(total).over(), 2)
    rows = db.execute(
        select(
            Expense.category_id,
            func.coalesce(Category.name, "Uncategorized").label("category"),
            total.label("total"),
            func.count().label("count"),
            share.label("share_percent"),
        )
        .select_from(Expense)
        .outerjoin(Category, Category.id == Expense.category_id)
        .where(*where)
        .group_by(Expense.category_id, Category.name)
        .order_by(total.desc(), Expense.category_id)
    )
    return [
        CategoryTotal(
            category_id=row.category_id,
            category=row.category,
            total=row.total,
            count=row.count,
            share_percent=row.share_percent,
        )
        for row in rows
    ]
