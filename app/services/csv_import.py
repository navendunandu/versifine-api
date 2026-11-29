"""Parse a bank statement CSV. Pure functions, no database."""

import csv
import hashlib
import io
import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

HEADER = ["date", "description", "amount"]
MAX_ROWS = 5_000
MAX_DESCRIPTION = 255

# Stricter than date.fromisoformat and Decimal, which also accept forms such as
# "20260105", "NaN" and "1e5".
_DATE = re.compile(r"\d{4}-\d{2}-\d{2}", re.ASCII)
_AMOUNT = re.compile(r"[+-]?\d{1,10}(\.\d{1,2})?", re.ASCII)


class CsvFormatError(ValueError):
    """The file as a whole cannot be read."""


@dataclass
class ParsedRow:
    spent_on: date
    description: str
    amount: Decimal
    import_hash: str


@dataclass
class ParsedFile:
    rows: int = 0
    skipped_credits: int = 0
    expenses: list[ParsedRow] = field(default_factory=list)
    errors: list[tuple[int, str]] = field(default_factory=list)


def parse_statement(content: bytes) -> ParsedFile:
    try:
        text = content.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise CsvFormatError("File must be UTF-8 encoded") from exc

    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    result = ParsedFile()
    seen: Counter[tuple[date, Decimal, str]] = Counter()

    try:
        header = [cell.strip().lower() for cell in next(reader, [])]
        if header != HEADER:
            raise CsvFormatError(f"Header must be: {','.join(HEADER)}")

        for cells in reader:
            if not any(cell.strip() for cell in cells):
                continue
            result.rows += 1
            if result.rows > MAX_ROWS:
                raise CsvFormatError(f"File has more than {MAX_ROWS} rows")
            try:
                spent_on, description, amount = _parse_row(cells)
            except ValueError as exc:
                result.errors.append((reader.line_num, str(exc)))
                continue
            if amount > 0:
                result.skipped_credits += 1
                continue

            # Counting repeats keeps two identical purchases in one file distinct,
            # while uploading the same file again produces the same hashes.
            key = (spent_on, amount, description.casefold())
            seen[key] += 1
            result.expenses.append(
                ParsedRow(spent_on, description, -amount, _row_hash(*key, seen[key]))
            )
    except csv.Error as exc:
        raise CsvFormatError(f"Malformed CSV near line {reader.line_num}") from exc

    return result


def _parse_row(cells: list[str]) -> tuple[date, str, Decimal]:
    if len(cells) != len(HEADER):
        raise ValueError(f"expected {len(HEADER)} columns, found {len(cells)}")
    raw_date, raw_description, raw_amount = (cell.strip() for cell in cells)

    if not _DATE.fullmatch(raw_date):
        raise ValueError("date must be YYYY-MM-DD")
    try:
        spent_on = date.fromisoformat(raw_date)
    except ValueError:
        raise ValueError("date does not exist") from None

    description = " ".join(raw_description.split())
    if not description:
        raise ValueError("description is empty")
    if len(description) > MAX_DESCRIPTION:
        raise ValueError(f"description is longer than {MAX_DESCRIPTION} characters")
    if "\x00" in description:
        raise ValueError("description contains a NUL character")

    if not _AMOUNT.fullmatch(raw_amount):
        raise ValueError("amount must be a number with at most 2 decimals")
    amount = Decimal(raw_amount).quantize(Decimal("0.01"))
    if amount == 0:
        raise ValueError("amount must not be zero")

    return spent_on, description, amount


def _row_hash(spent_on: date, amount: Decimal, description: str, occurrence: int) -> str:
    raw = f"{spent_on.isoformat()}|{amount}|{occurrence}|{description}"
    return hashlib.sha256(raw.encode()).hexdigest()
