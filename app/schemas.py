from datetime import date, datetime
from decimal import Decimal
from typing import Annotated, Literal, Self

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    EmailStr,
    Field,
    StringConstraints,
    model_validator,
)


def _no_nul(value: str) -> str:
    # Postgres text cannot hold NUL; without this it would surface as a 500.
    if "\x00" in value:
        raise ValueError("must not contain NUL characters")
    return value


NoNul = AfterValidator(_no_nul)
MAX_ID = 2**63 - 1

Id = Annotated[int, Field(ge=1, le=MAX_ID)]
Amount = Annotated[Decimal, Field(gt=0, max_digits=12, decimal_places=2)]
AmountFilter = Annotated[Decimal, Field(ge=0, max_digits=12, decimal_places=2)]
Description = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255), NoNul
]
CategoryName = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50), NoNul
]
Email = Annotated[EmailStr, AfterValidator(str.lower)]


class RequestModel(BaseModel):
    # A misspelled field is an error, not something to drop silently.
    model_config = ConfigDict(extra="forbid")


class ResponseModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# Auth


class UserCreate(RequestModel):
    email: Email
    password: Annotated[str, Field(min_length=8, max_length=128)]


class UserOut(ResponseModel):
    id: int
    email: str
    created_at: datetime


class Token(ResponseModel):
    access_token: str
    token_type: Literal["bearer"] = "bearer"  # noqa: S105
    expires_in: int


# Categories


class CategoryIn(RequestModel):
    name: CategoryName


class CategoryOut(ResponseModel):
    id: int
    name: str


# Expenses


class ExpenseCreate(RequestModel):
    amount: Amount
    description: Description
    spent_on: date
    category_id: Id | None = None


class ExpenseUpdate(RequestModel):
    # Only fields present in the body are applied. The None defaults mean "not sent";
    # an explicit null still fails validation, except for category_id, where it
    # clears the category.
    amount: Amount = None
    description: Description = None
    spent_on: date = None
    category_id: Id | None = None


class ExpenseOut(ResponseModel):
    id: int
    amount: Decimal
    description: str
    spent_on: date
    category_id: int | None
    created_at: datetime
    updated_at: datetime


class CategorySuggestion(ResponseModel):
    expense_id: int
    category: CategoryOut | None


class ExpensePage(ResponseModel):
    items: list[ExpenseOut]
    total: int
    page: int
    page_size: int
    pages: int


class DateRange(RequestModel):
    date_from: date | None = None
    date_to: date | None = None

    @model_validator(mode="after")
    def _dates_in_order(self) -> Self:
        if self.date_from and self.date_to and self.date_from > self.date_to:
            raise ValueError("date_from must not be after date_to")
        return self


class ExpenseQuery(DateRange):
    category_id: Id | None = None
    uncategorized: bool = False
    min_amount: AmountFilter | None = None
    max_amount: AmountFilter | None = None
    q: Annotated[str, Field(min_length=1, max_length=255), NoNul] | None = None
    sort: Literal["spent_on", "-spent_on", "amount", "-amount", "created_at", "-created_at"] = (
        "-spent_on"
    )
    page: Annotated[int, Field(ge=1, le=100_000)] = 1
    page_size: Annotated[int, Field(ge=1, le=100)] = 20

    @model_validator(mode="after")
    def _filters_consistent(self) -> Self:
        if (
            self.min_amount is not None
            and self.max_amount is not None
            and self.min_amount > self.max_amount
        ):
            raise ValueError("min_amount must not exceed max_amount")
        if self.uncategorized and self.category_id is not None:
            raise ValueError("category_id and uncategorized cannot be combined")
        return self


# Import


class ImportRowError(ResponseModel):
    line: int
    message: str


class ImportResult(ResponseModel):
    rows: int
    imported: int
    duplicates: int
    skipped_credits: int
    errors: list[ImportRowError]


# Summaries


class MonthlyTotal(ResponseModel):
    month: str
    total: Decimal
    count: int


class CategoryTotal(ResponseModel):
    category_id: int | None
    category: str
    total: Decimal
    count: int
    share_percent: Decimal
