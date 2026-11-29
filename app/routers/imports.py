from fastapi import APIRouter, HTTPException, UploadFile, status
from sqlalchemy.dialects.postgresql import insert

from app.deps import CurrentUser, DbSession
from app.models import Expense
from app.schemas import ImportResult, ImportRowError
from app.services.csv_import import CsvFormatError, parse_statement

router = APIRouter(prefix="/expenses", tags=["import"])

MAX_BYTES = 2 * 1024 * 1024


@router.post("/import")
def import_expenses(file: UploadFile, db: DbSession, user: CurrentUser) -> ImportResult:
    """Import `date,description,amount`. Negative amounts are expenses; credits are skipped."""
    content = file.file.read(MAX_BYTES + 1)
    if len(content) > MAX_BYTES:
        raise HTTPException(status.HTTP_413_CONTENT_TOO_LARGE, "File is larger than 2 MB")
    try:
        parsed = parse_statement(content)
    except CsvFormatError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc

    imported = 0
    if parsed.expenses:
        inserted = db.scalars(
            insert(Expense)
            .on_conflict_do_nothing(index_elements=["user_id", "import_hash"])
            .returning(Expense.id),
            [
                {
                    "user_id": user.id,
                    "spent_on": row.spent_on,
                    "description": row.description,
                    "amount": row.amount,
                    "import_hash": row.import_hash,
                }
                for row in parsed.expenses
            ],
        )
        imported = len(inserted.all())
        db.commit()

    return ImportResult(
        rows=parsed.rows,
        imported=imported,
        duplicates=len(parsed.expenses) - imported,
        skipped_credits=parsed.skipped_credits,
        errors=[ImportRowError(line=line, message=message) for line, message in parsed.errors],
    )
