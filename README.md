# csv-schema

Declarative schemas for tabular data: typed values out, and **every problem in
the file reported at once** instead of the first one.

## Problem

Loading a CSV with `csv.DictReader` and a pile of `int(row["x"])` goes wrong in
the same ways every time:

- It stops at the first bad cell. The person who produced the file gets one
  message, fixes it, re-uploads, and gets the next one. A half-hour fix becomes
  a week of round trips.
- The header has a typo, and 40,000 rows are read before anything notices —
  then the one message that matters is buried.
- `int("4.5")` raises and `int(float("4.5"))` is `4`, so a data error becomes a
  wrong total.
- `float("nan")` is accepted, compares false against everything including
  itself, and silently poisons every sum it reaches.
- `"1,234"` is refused as not-a-number, which is technically right and
  practically useless.
- `03/04/2024` is parsed as April 3rd on one continent and March 4th on the
  other, with nothing to say which the file meant.

## Install

```bash
pip install -e ".[dev]"
```

Requires Python 3.10+. No runtime dependencies.

## Usage

```python
from csv_schema import DateField, DecimalField, EnumField, Schema, TextField

INVOICES = Schema(
    {
        "number":   TextField(pattern=r"INV-\d{4}"),
        "customer": TextField(min_length=2, max_length=40, collapse_whitespace=True),
        "amount":   DecimalField(places=2, minimum=0),
        "currency": EnumField(values={"brl": "BRL", "usd": "USD", "eur": "EUR"}),
        "issued":   DateField(formats=("%Y-%m-%d", "%d/%m/%Y")),
        "paid":     BooleanField(required=False, default=False),
    },
    unique=["number"],
    rules=[due_after_issue],
)

report = INVOICES.read_file("invoices.csv")
if not report.ok:
    print(report.summary())
for row in report.rows:
    row["amount"] * 3          # Decimal('15.00'), not 15.000000000000002
```

```
6 rows, 5 with problems, 7 problems in total
  amount: 1
    row 2: has 3 decimal places, more than the 2 allowed
  customer: 1
    row 3: is 1 characters, below the minimum of 2
  currency: 1
    row 3: 'GBP' is not one of 'brl', 'eur', 'usd'
  row rules: 2
    row 4: due 2024-02-01 is before issued 2024-03-01
    row 5: a paid invoice cannot be for zero
  due: 1
    row 7: is missing from this row (the row is short)
```

### Fields

`TextField`, `IntegerField`, `FloatField`, `DecimalField`, `BooleanField`,
`DateField`, `DateTimeField`, `TimeField`, `EnumField`. Each takes `required`,
`default`, `null_values`, `strip`; numerics take `minimum`, `maximum` and
`thousands`; text takes lengths, `pattern`, `choices` and case folding.

### Rules spanning columns

```python
def due_after_issue(row):
    if row["due"] < row["issued"]:
        return f"due {row['due']} is before issued {row['issued']}"
    return None
```

A rule returns `None` or a message. It runs only on rows whose cells all
coerced, since otherwise it would be handed a row missing the value it checks.

### Uniqueness

```python
Schema(fields, unique=["number", ("warehouse", "sku")])
```

Checked on coerced values, so `1` and `01` are caught as the same id.

## Decisions worth knowing

**Coercion returns a value or a message, never an exception.** A file has
thousands of rows and the caller wants all of their problems; raising per cell
makes that impossible without a try block per cell.

**Every problem in a row is reported, not just the first.** A row with five
bad cells produces five messages, because fixing them one per upload is how a
half-hour job becomes a week.

**Header problems stop before any row is read.** Reading 40,000 rows to
discover there is no `amount` column wastes the reader's time and buries the
one message that matters.

**A missing column suggests the closest header in the file.** A header typo is
the single most common reason a file fails to load, and "is missing" without a
suggestion means comparing two lists by eye.

**A missing *optional* column is allowed, and its rows get the default.** A
field that is not required having no column at all is a legitimate case — an
export from an older version of a system — and demanding its header made
"optional column" impossible to express.

**`4.0` is a whole number; `4.5` is refused rather than truncated.** The first
is what a spreadsheet writes for 4. The second is a data error, and
truncating it turns that into a wrong total.

**`nan` and `inf` are refused by default.** Not-a-number compares false
against everything including itself and poisons every total it reaches, and
nothing that writes it into a CSV column meant it.

**Thousands separators are stripped.** `1,234` is a number that a spreadsheet
wrote, and refusing it is technically right and practically useless.

**Dates need explicit formats.** `03/04/2024` is two different dates on two
continents, and a parser that silently picks one is worse than one that asks.

**`Decimal` for money, kept exact, with trailing zeros preserved.** A money
column of `10.00` should not print as `10`.

**A boolean spelling that is also a null marker is refused at definition.**
`0` is a common false and a common "no value", and a field cannot treat one
spelling as both without the result depending on which check ran first.

**Errors group by column.** One column with 4,000 bad dates is one mistake in
one export, and a flat list of 4,000 messages hides that. The summary also
collapses repeated messages to one example each.

**Errors are capped (1,000 by default).** A file read with the wrong delimiter
should not produce forty thousand messages.

**A short row says it is short.** That is different from an empty cell, and
saying so is what makes a truncated export findable.

**A long row names the likely cause.** More cells than the header almost
always means an unquoted delimiter inside a value.

**Empty optional values are not duplicates of each other.** SQL treats NULLs
as distinct in a unique index, and a file with two blank optional references
is normal.

**The header is read with `utf-8-sig` and the BOM stripped.** Otherwise it
becomes part of the first column's name, which then appears to be missing —
for a reason invisible in any editor.

**Impossible constraints are refused at definition, not at parse.** A
`min_length` above a `max_length`, a `minimum` above a `maximum`, an empty
`choices` list, both `lower` and `upper`, enum values differing only in case:
each would otherwise reject every row in the file for a reason that reads like
a data problem.

**Patterns are shown as written, not as `repr`.** `'INV-\\d{4}'` is not
something to put in front of whoever produced the file.

## Architecture

| Module      | Responsibility                                               |
| ----------- | ------------------------------------------------------------ |
| `fields.py` | Field types: emptiness, coercion, per-value constraints.       |
| `schema.py` | Headers, rows, error collection, uniqueness, rules, writing.   |

```
src/csv_schema/
    __init__.py  fields.py  schema.py
tests/
    test_fields.py  test_schema.py
```

## Tests

```bash
pytest
```

144 tests. Bugs the demo caught:

- **A missing optional column was an error**, which made "optional column"
  impossible to express.
- **A header failure was summarised as "0 rows, 0 with problems"** — true,
  because no row had been read, and thoroughly misleading.
- **Patterns printed with doubled backslashes** in both the schema description
  and the error messages.

## Known limitations

- **CSV and TSV only.** No Excel, no Parquet, no fixed-width.
- **The whole report is held in memory.** Rows accumulate in a list, so a file
  larger than memory needs `parse_row` driven directly over a reader.
- **Uniqueness holds every key seen.** On a very large file that set is the
  memory high-water mark.
- **No cross-row rules beyond uniqueness.** "These rows must sum to the total
  in the trailer" has to be checked by the caller afterwards.
- **No type inference.** A schema is written, never guessed — deliberately,
  but it does mean there is no "profile this file for me" entry point.
- **No nested or repeated structures.** One cell is one scalar.
- **Field order in a report follows the schema, not the file.**

## License

MIT — see [LICENSE](LICENSE).
