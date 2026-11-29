import json

from fastapi import FastAPI, Request, Response, status
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from sqlalchemy import text

from app.deps import DbSession
from app.routers import auth, categories, expenses, imports, summaries

app = FastAPI(
    title="Versifine API",
    version="1.0.0",
    description="Expense tracking: per-user expenses, CSV import and SQL summaries.",
)

app.include_router(auth.router)
app.include_router(categories.router)
app.include_router(expenses.router)
app.include_router(imports.router)
app.include_router(summaries.router)


@app.exception_handler(RequestValidationError)
def validation_error(request: Request, exc: RequestValidationError) -> Response:
    """The usual 422 body without the rejected input.

    Echoing it would send passwords back, and values such as NaN or an unpaired
    surrogate cannot be encoded, turning the 422 into a 500. ASCII-only JSON covers
    the same problem in field names.
    """
    errors = [{key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()]
    return Response(
        json.dumps({"detail": jsonable_encoder(errors)}),
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        media_type="application/json",
    )


@app.get("/health", tags=["health"])
def health(db: DbSession) -> dict[str, str]:
    db.execute(text("SELECT 1"))
    return {"status": "ok"}
