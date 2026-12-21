"""A schema over a file: headers, rows, errors and row-level rules.

The design rests on one decision: **every problem in the file is reported, not
the first**. Whoever produced a bad export wants one list of what to fix, and
a parser that stops at row 3 of 40,000 turns a half-hour fix into a week of
round trips. So errors accumulate and parsing continues, bounded by a cap so
a file with the wrong delimiter does not produce forty thousand messages.

The second decision: a header mismatch is reported before any row is read.
Reading 40,000 rows to discover the file has no `amount` column wastes the
reader's time and buries the one message that matters.
"""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass, field as dataclass_field
from typing import Any, Callable, Iterable, Iterator, Mapping, Sequence

from .fields import Field, SchemaError, TextField

__all__ = ["Error", "Report", "Row", "Schema", "Rule"]


@dataclass(frozen=True)
class Error:
    """One problem, located precisely enough to fix it."""

    row: int
    column: str
    message: str
    value: str = ""

    def __str__(self) -> str:
        where = f"row {self.row}" if self.row else "header"
        if self.column:
            where += f", column {self.column!r}"
        return f"{where}: {self.message}"


@dataclass(frozen=True)
class Row:
    """One parsed row: its values, its number, and its original text."""

    number: int
    values: Mapping[str, Any]
    raw: Mapping[str, str] = dataclass_field(default_factory=dict)

    def __getitem__(self, column: str) -> Any:
        return self.values[column]

    def __contains__(self, column: object) -> bool:
        return column in self.values

    def get(self, column: str, default: Any = None) -> Any:
        return self.values.get(column, default)

    def as_dict(self) -> dict[str, Any]:
        return dict(self.values)


#: A row-level rule: given a parsed row, return None if it is fine or a
#: message if it is not. For the checks a single column cannot make, such as
#: an end date that must follow a start date.
Rule = Callable[[Row], "str | None"]


@dataclass
class Report:
    """The outcome of reading a file."""

    rows: list[Row] = dataclass_field(default_factory=list)
    errors: list[Error] = dataclass_field(default_factory=list)
    #: How many rows the file had, including those that failed. ``len(rows)``
    #: only counts the ones that survived, and the difference is the number
    #: people ask about first.
    total: int = 0
    truncated: bool = False

    @property
    def ok(self) -> bool:
        return not self.errors

    def __bool__(self) -> bool:
        return self.ok

    @property
    def failed(self) -> int:
        """How many rows had at least one problem."""
        return len({error.row for error in self.errors if error.row})

    def errors_by_column(self) -> dict[str, list[Error]]:
        """Grouped by column, because the fix is usually per column.

        One column with 4,000 bad dates is one mistake in one export, and a
        flat list of 4,000 messages hides that.
        """
        grouped: dict[str, list[Error]] = {}
        for error in self.errors:
            grouped.setdefault(error.column, []).append(error)
        return grouped

    def summary(self) -> str:
        if self.ok:
            return f"{self.total} rows, no problems"
        if self.total == 0 and all(error.row == 0 for error in self.errors):
            # Header errors are returned before any row is read, so the row
            # counts are all zero and reporting them reads as "nothing was
            # wrong with any row", which is true and thoroughly misleading.
            lines = [
                f"the header does not match the schema "
                f"({len(self.errors)} problem(s)); no rows were read"
            ]
            lines.extend(f"  {error}" for error in self.errors)
            return "\n".join(lines)
        lines = [
            f"{self.total} rows, {self.failed} with problems, "
            f"{len(self.errors)} problems in total"
            + (" (stopped early)" if self.truncated else "")
        ]
        for column, errors in self.errors_by_column().items():
            where = column or "row rules"
            lines.append(f"  {where}: {len(errors)}")
            seen: set[str] = set()
            for error in errors:
                if error.message in seen:
                    continue
                seen.add(error.message)
                lines.append(f"    row {error.row}: {error.message}")
                if len(seen) == 3:
                    remaining = len({e.message for e in errors}) - 3
                    if remaining > 0:
                        lines.append(f"    ... and {remaining} other kinds")
                    break
        return "\n".join(lines)

    def raise_if_failed(self) -> "Report":
        if not self.ok:
            raise SchemaError(self.summary())
        return self


class Schema:
    """A list of fields, plus the rules that span them."""

    def __init__(
        self,
        fields: Mapping[str, Field] | Sequence[Field],
        *,
        rules: Iterable[Rule] = (),
        allow_extra: bool = True,
        require_all: bool = True,
        max_errors: int = 1000,
        unique: Iterable[str | Sequence[str]] = (),
    ) -> None:
        prepared: list[Field] = []
        if isinstance(fields, Mapping):
            for name, item in fields.items():
                if not item.name:
                    item.name = name
                prepared.append(item)
        else:
            prepared = list(fields)

        for item in prepared:
            if not item.name:
                raise SchemaError(
                    "a field given as a list needs a name; only fields given "
                    "as a mapping take theirs from the key"
                )
        names = [item.name for item in prepared]
        duplicates = {name for name in names if names.count(name) > 1}
        if duplicates:
            raise SchemaError(
                f"column {', '.join(sorted(duplicates))} is declared twice"
            )
        if not prepared:
            raise SchemaError("a schema needs at least one field")

        self.fields: dict[str, Field] = {item.name: item for item in prepared}
        self.rules = tuple(rules)
        self.allow_extra = allow_extra
        self.require_all = require_all
        if max_errors < 1:
            raise SchemaError("max_errors must be at least 1")
        self.max_errors = max_errors

        self.unique: tuple[tuple[str, ...], ...] = tuple(
            (item,) if isinstance(item, str) else tuple(item) for item in unique
        )
        for group in self.unique:
            unknown = [name for name in group if name not in self.fields]
            if unknown:
                raise SchemaError(
                    f"unique constraint names columns the schema does not "
                    f"have: {', '.join(unknown)}"
                )

    # -- introspection ---------------------------------------------------

    @property
    def columns(self) -> list[str]:
        return list(self.fields)

    @property
    def required_columns(self) -> list[str]:
        return [name for name, item in self.fields.items() if item.required]

    def describe(self) -> str:
        lines = [f"{len(self.fields)} columns"]
        lines.extend(f"  {item.describe()}" for item in self.fields.values())
        for group in self.unique:
            lines.append(f"  unique: {', '.join(group)}")
        if self.rules:
            lines.append(f"  {len(self.rules)} row rule(s)")
        return "\n".join(lines)

    def header(self) -> list[str]:
        return self.columns

    # -- reading -----------------------------------------------------------

    def check_header(self, header: Sequence[str]) -> list[Error]:
        """Problems with the header alone, found before any row is read."""
        errors: list[Error] = []
        seen = [name.strip() for name in header]
        duplicates = {name for name in seen if seen.count(name) > 1 and name}
        for name in sorted(duplicates):
            errors.append(
                Error(
                    row=0,
                    column=name,
                    message=(
                        f"appears {seen.count(name)} times in the header; "
                        "only one of them could ever be read"
                    ),
                )
            )
        if self.require_all:
            for name in self.required_columns:
                # Required fields only. A field that is not required having no
                # column at all is a legitimate, common case - an export from
                # an older version of the system - and demanding its header
                # made "optional column" impossible to express. Its rows get
                # the field's default.
                if name not in seen:
                    close = _closest(name, seen)
                    hint = f"; the file has {close!r}" if close else ""
                    errors.append(
                        Error(
                            row=0,
                            column=name,
                            message=f"is missing from the file{hint}",
                        )
                    )
        if not self.allow_extra:
            for name in seen:
                if name and name not in self.fields:
                    errors.append(
                        Error(
                            row=0,
                            column=name,
                            message="is in the file but not in the schema",
                        )
                    )
        return errors

    def parse_row(self, raw: Mapping[str, str], number: int) -> tuple[Row | None, list[Error]]:
        """Parse one row's worth of text. Every column is attempted."""
        values: dict[str, Any] = {}
        errors: list[Error] = []
        for name, item in self.fields.items():
            text = raw.get(name)
            if text is None:
                # A short row: the file has fewer cells than the header. Real,
                # and distinct from an empty cell, so it says so.
                if item.required:
                    errors.append(
                        Error(
                            row=number,
                            column=name,
                            message="is missing from this row (the row is short)",
                        )
                    )
                else:
                    values[name] = item.default
                continue
            value, problem = item.parse(text)
            if problem is not None:
                errors.append(
                    Error(row=number, column=name, message=problem, value=text)
                )
            else:
                values[name] = value
        if errors:
            return None, errors

        row = Row(number=number, values=values, raw=dict(raw))
        for rule in self.rules:
            message = rule(row)
            if message:
                errors.append(
                    Error(row=number, column="", message=message)
                )
        if errors:
            return None, errors
        return row, []

    def read(
        self,
        source: Iterable[str] | str,
        *,
        delimiter: str = ",",
        skip_blank: bool = True,
    ) -> Report:
        """Read a whole file and report everything wrong with it."""
        if isinstance(source, str):
            source = io.StringIO(source)
        reader = csv.reader(source, delimiter=delimiter)
        report = Report()

        try:
            header = next(reader)
        except StopIteration:
            report.errors.append(
                Error(row=0, column="", message="the file is empty")
            )
            return report
        header = [name.strip().lstrip("\ufeff") for name in header]

        header_errors = self.check_header(header)
        if header_errors:
            # Returned before any row is read: finding out after 40,000 rows
            # that there is no 'amount' column wastes the reader's time and
            # buries the one message that matters.
            report.errors.extend(header_errors)
            return report

        seen_keys: dict[tuple[str, ...], dict[tuple[Any, ...], int]] = {
            group: {} for group in self.unique
        }

        for offset, cells in enumerate(reader, start=2):
            if skip_blank and not any(cell.strip() for cell in cells):
                continue
            report.total += 1
            raw = dict(zip(header, cells))
            if len(cells) > len(header):
                report.errors.append(
                    Error(
                        row=offset,
                        column="",
                        message=(
                            f"has {len(cells)} cells but the header has "
                            f"{len(header)}; the extra values were ignored, "
                            "which usually means an unquoted delimiter"
                        ),
                    )
                )
            row, errors = self.parse_row(raw, offset)
            if errors:
                report.errors.extend(errors)
            elif row is not None:
                duplicate = self._check_unique(row, seen_keys)
                if duplicate is not None:
                    report.errors.append(duplicate)
                else:
                    report.rows.append(row)
            if len(report.errors) >= self.max_errors:
                report.truncated = True
                break
        return report

    def _check_unique(
        self,
        row: Row,
        seen: Mapping[tuple[str, ...], dict[tuple[Any, ...], int]],
    ) -> Error | None:
        for group in self.unique:
            key = tuple(row.values.get(name) for name in group)
            if None in key:
                # An optional column left empty is not a duplicate of another
                # empty one: SQL treats NULLs as distinct in a unique index,
                # and a file with two blank optional references is normal.
                continue
            table = seen[group]
            if key in table:
                return Error(
                    row=row.number,
                    column=", ".join(group),
                    message=(
                        f"{', '.join(map(str, key))} already appeared on row "
                        f"{table[key]}"
                    ),
                )
            table[key] = row.number
        return None

    def read_file(self, path: Any, *, encoding: str = "utf-8-sig", **kwargs: Any) -> Report:
        """Read a path. ``utf-8-sig`` by default, since exports carry a BOM."""
        with open(path, "r", encoding=encoding, newline="") as handle:
            return self.read(handle, **kwargs)

    def write(self, rows: Iterable[Mapping[str, Any]], handle: Any, **kwargs: Any) -> int:
        """Write rows back out in the schema's column order.

        Here so a cleaned file can be produced from a report without the
        caller having to remember the order, which is the usual next step
        after fixing one.
        """
        writer = csv.DictWriter(
            handle, fieldnames=self.columns, extrasaction="ignore", **kwargs
        )
        writer.writeheader()
        count = 0
        for row in rows:
            values = row.as_dict() if isinstance(row, Row) else dict(row)
            writer.writerow(values)
            count += 1
        return count


def _closest(name: str, candidates: Sequence[str]) -> str | None:
    """The most likely intended spelling, for a 'did you mean' hint.

    A header typo is the single most common reason a file fails to load, and
    "is missing" without a suggestion sends the reader to compare two lists
    by eye.
    """
    import difflib

    matches = difflib.get_close_matches(name, [c for c in candidates if c], 1, 0.7)
    return matches[0] if matches else None
