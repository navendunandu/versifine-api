# Versifine API

[![CI](https://github.com/navendunandu/versifine-api/actions/workflows/ci.yml/badge.svg)](https://github.com/navendunandu/versifine-api/actions/workflows/ci.yml)

An expense tracking REST API: JWT accounts, expenses with categories, filtering and pagination,
bank statement import, spending summaries computed in SQL, and category suggestions from an LLM.

**Stack:** Python 3.14, FastAPI, SQLAlchemy 2, Pydantic 2, PostgreSQL 17, Alembic, Google Gemini,
pytest, Docker, GitHub Actions.

## Quick start

You need Docker.

```sh
git clone https://github.com/navendunandu/versifine-api.git
cd versifine-api
cp .env.example .env    # then fill in the first two values; the file says how
docker compose up -d --build --wait
```

The API is at <http://localhost:8000>, with interactive docs at <http://localhost:8000/docs>.
Migrations run when the container starts. Nothing starts until both secrets are set.

Category suggestions are optional: set `GEMINI_API_KEY` in `.env` and run the last command again.
Without a key that one endpoint returns 503 and everything else works.

## Endpoints

| Method and path | Purpose | Success | Notable errors |
|---|---|---|---|
| `POST /auth/register` | Create an account with default categories | 201 | 409 email taken |
| `POST /auth/login` | Get a bearer token (60 minutes) | 200 | 401 |
| `GET /categories` | List categories | 200 | |
| `POST /categories` | Create a category | 201 | 409 name taken |
| `PATCH /categories/{id}` | Rename | 200 | 404, 409 |
| `DELETE /categories/{id}` | Delete | 204 | 404, 409 in use |
| `GET /expenses` | Filter, sort, paginate | 200 | 422 bad filter |
| `POST /expenses` | Create, optionally with `Idempotency-Key` | 201 | 409 key reused, 422 |
| `GET /expenses/{id}` | Read one | 200 | 404 |
| `PATCH /expenses/{id}` | Change some fields | 200 | 404, 422 |
| `DELETE /expenses/{id}` | Delete | 204 | 404 |
| `POST /expenses/{id}/suggest-category` | Suggest a category with Gemini | 200 | 404, 502, 503, 504 |
| `POST /expenses/import` | Import a CSV statement | 200 | 413, 422 |
| `GET /summaries/monthly?year=` | Twelve monthly totals | 200 | 422 |
| `GET /summaries/categories` | Totals and shares per category | 200 | 422 |
| `GET /health` | Liveness, including the database | 200 | |

`GET /expenses` accepts `category_id`, `uncategorized`, `date_from`, `date_to`, `min_amount`,
`max_amount`, `q` (text in the description), `sort` (`spent_on`, `amount` or `created_at`, with a
leading `-` for descending), `page` and `page_size` (at most 100).

## Try it with curl

Run these in order in a bash shell (Git Bash works on Windows).

Register, log in, and keep the token:

```bash
API=http://localhost:8000

curl -s -X POST $API/auth/register -H 'Content-Type: application/json' \
  -d '{"email": "demo@example.com", "password": "demo-password-1"}'

TOKEN=$(curl -s -X POST $API/auth/login \
  -d 'username=demo@example.com' -d 'password=demo-password-1' \
  | sed -E 's/.*"access_token":"([^"]+)".*/\1/')
AUTH="Authorization: Bearer $TOKEN"
```

List the default categories and create one:

```bash
curl -s $API/categories -H "$AUTH"

CATEGORY=$(curl -s -X POST $API/categories -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"name": "Eating out"}' | sed -E 's/.*"id":([0-9]+).*/\1/')
```

Create an expense. Sending it twice with the same key creates one expense, and the second response
carries `Idempotent-Replayed: true`:

```bash
for attempt in 1 2; do
  curl -s -i -X POST $API/expenses -H "$AUTH" -H 'Content-Type: application/json' \
    -H 'Idempotency-Key: lunch-2026-01-15' \
    -d '{"amount": "250.00", "description": "Lunch", "spent_on": "2026-01-15", "category_id": '$CATEGORY'}'
  echo
done
```

Import a statement. Upload it again and every debit is reported as a duplicate:

```bash
cat > statement.csv <<'EOF'
date,description,amount
2026-01-02,Grocery store,-450.75
2026-01-03,Salary,50000.00
2026-01-04,"Dinner, two people",-1200.00
2026-01-05,Broken row,abc
EOF

curl -s -X POST $API/expenses/import -H "$AUTH" -F 'file=@statement.csv'
curl -s -X POST $API/expenses/import -H "$AUTH" -F 'file=@statement.csv'
```

Filter, sort and paginate:

```bash
curl -s "$API/expenses?date_from=2026-01-01&min_amount=300&sort=-amount&page=1&page_size=10" -H "$AUTH"
```

Summaries:

```bash
curl -s "$API/summaries/monthly?year=2026" -H "$AUTH"
curl -s "$API/summaries/categories?date_from=2026-01-01&date_to=2026-01-31" -H "$AUTH"
```

Ask for a category suggestion. It saves nothing, and needs a Gemini key (503 without one):

```bash
EXPENSE=$(curl -s "$API/expenses?q=dinner" -H "$AUTH" | sed -E 's/.*"items":\[\{"id":([0-9]+).*/\1/')

curl -s -X POST $API/expenses/$EXPENSE/suggest-category -H "$AUTH"
```

Categorise that expense, then delete it:

```bash
curl -s -X PATCH $API/expenses/$EXPENSE -H "$AUTH" -H 'Content-Type: application/json' \
  -d '{"category_id": '$CATEGORY'}'

curl -s -o /dev/null -w '%{http_code}\n' -X DELETE $API/expenses/$EXPENSE -H "$AUTH"
```

## CSV format

```csv
date,description,amount
2026-01-02,Grocery store,-450.75
2026-01-03,Salary,50000.00
```

- The header must be exactly these three columns, in any letter case. Dates are `YYYY-MM-DD`.
- **Negative amounts are money out and become expenses. Positive amounts are credits and are
  skipped.** The response counts them.
- Bad rows are reported with their line number and the rest still import.
- Limits: UTF-8, 2 MB, 5,000 rows. A file that cannot be read at all is rejected whole.
- Imported expenses start uncategorized.

## Architecture

```mermaid
flowchart LR
    Client -->|JSON, CSV| Schemas[Pydantic schemas<br/>validate]
    Schemas --> Auth[JWT dependency<br/>current user]
    Auth --> Routers[Routers<br/>scope every query to the user]
    Routers --> CSV[CSV parser<br/>pure functions]
    Routers --> AI[Categorizer] --> Gemini[(Gemini API)]
    Routers --> ORM[SQLAlchemy] --> PG[(PostgreSQL<br/>constraints, aggregation)]
```

```mermaid
erDiagram
    users ||--o{ categories : owns
    users ||--o{ expenses : owns
    categories |o--o{ expenses : groups
    users {
        bigint id PK
        varchar email UK
        varchar password_hash
    }
    categories {
        bigint id PK
        bigint user_id FK
        varchar name "unique per user, ignoring case"
    }
    expenses {
        bigint id PK
        bigint user_id FK
        bigint category_id FK "nullable"
        numeric amount "12,2 and above zero"
        varchar description
        date spent_on
        varchar idempotency_key "unique per user"
        varchar import_hash "unique per user"
    }
```

```
app/
  main.py        app, routers, error format      security.py  Argon2 and JWT
  config.py      settings from the environment   deps.py      session and current user
  db.py          engine, constraint to 409       routers/     one file per resource
  models.py      tables and constraints          services/    CSV parsing, Gemini client
  schemas.py     request and response shapes
migrations/      Alembic                         tests/       pytest
```

### Decisions

- **The database enforces the rules.** Uniqueness and references are constraints, and a violation
  becomes a 409. Checking first and writing second would race. The foreign key from expenses is
  `(category_id, user_id)`, so using another user's category is impossible even if a query forgets
  to check.
- **Other users' rows return 404, not 403**, so ids cannot be probed.
- **Idempotent create.** A network retry must not record a purchase twice. The key is unique per
  user and the insert uses `ON CONFLICT DO NOTHING`, so simultaneous retries are safe. A hash of the
  body is stored with it, so reusing a key for a different expense is a 409.
- **Idempotent import.** Each row is hashed from its date, amount, description and how many times it
  has already appeared in the file. Uploading a statement twice adds nothing, while two identical
  coffees on one day both survive.
- **Summaries are SQL.** `SUM` and `GROUP BY` run next to the data. `generate_series` supplies the
  empty months, and a window function computes each category's share in the same query.
- **Money is `NUMERIC` and `Decimal`**, and a string in JSON, so it never passes through a float.
- **Offset pagination.** Simple, and allows jumping to a page. Deep pages get slower, and rows
  inserted between requests can shift; keyset pagination is the fix if that matters. Every sort
  ends with `id`, so the order is always well defined.
- **Synchronous SQLAlchemy.** FastAPI runs these endpoints in a thread pool. The work is short
  queries, so async would add complexity without a measured need.
- **Validation errors do not echo the input**, which would return rejected passwords.

- **The LLM suggests; the user decides.** A wrong guess never changes financial data, and the endpoint
  is safe to call again. Gemini may only answer with the number of one of the user's own categories,
  and the number is checked in code, so instructions hidden in a bank description can at worst cause
  a bad suggestion.
- **The LLM is kept at arm's length.** The database transaction ends before the call, so a slow
  provider cannot use up the connection pool. There is a 10 second timeout and no hidden retry. All
  Gemini code is in one file, and the tests run the real SDK against a fake server, so CI needs no key.

### Privacy

A suggestion sends Google the expense's description and the user's category names. It never sends
amounts, dates, emails or ids, and requests are made with `store=False`, because the API keeps them
by default. On Gemini's free tier Google may still use content to improve its products; on the paid
tier it does not. Use the free tier only with made-up data.

### Known limits

- No refresh tokens, token revocation or rate limiting.
- Migrations on startup suit a single instance; several would need a separate release step.
- One currency.
- No per-user quota on suggestions, so set a spending limit with Google.
- Two statements that each cover part of the same day can misjudge identical rows as duplicates.
- An import hash belongs to the row as imported, so editing an imported expense does not make a
  later upload add it again, but deleting it does.

## Tests

They run against a real PostgreSQL, because the summaries and `ON CONFLICT` are PostgreSQL features.
The schema comes from the migrations, and each test is rolled back.

```sh
python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements-dev.txt
docker compose --profile test up -d --wait db-test
pytest
```

The test database is a separate in-memory container on port 5433. The suite refuses to run against
any database whose name does not end in `_test`.

CI runs ruff, pytest and a check that models and migrations agree, then builds the image and waits
for the whole stack to become healthy.
