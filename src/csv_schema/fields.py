"""Field types: what a cell may hold, and how its text becomes a value.

Every field does the same three things in the same order — decide whether the
cell is empty, turn text into a value, then check the value against the
field's own constraints — because the alternative is each type inventing its
own answer to "is an empty string missing or is it an empty string".

The central decision: coercion returns a value *or* a message, never an
exception. A file has thousands of rows and the caller wants all of their
problems, not the first one; raising per cell makes that impossible without a
try block per cell.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field as dataclass_field
from datetime import date, datetime, time
from decimal import Decimal, InvalidOperation
from typing import Any, Callable, Iterable, Mapping, Sequence

__all__ = [
    "BooleanField",
    "DateField",
    "DateTimeField",
    "DecimalField",
    "EnumField",
    "Field",
    "FloatField",
    "IntegerField",
    "SchemaError",
    "TextField",
    "TimeField",
]


class SchemaError(ValueError):
    """A schema that cannot be used. Raised at definition, not at parse."""


#: What a field returns: the coerced value, or a message saying why not. A
#: message is a plain string so it can be shown to whoever produced the file,
#: who is usually not a programmer.
Coerced = tuple[Any, None] | tuple[None, str]


@dataclass
class Field:
    """Base class: emptiness, then coercion, then constraints."""

    #: Column header in the file. Defaults to the attribute name the schema
    #: was given, which is what the caller usually wants.
    name: str = ""
    required: bool = True
    #: Used when the cell is empty and the field is not required. Kept
    #: separate from ``required`` so "optional, defaults to 0" and "optional,
    #: stays None" are both sayable.
    default: Any = None
    #: Extra strings that count as empty, beyond "" and whitespace. Files from
    #: real systems write NULL, N/A, -, and worse.
    null_values: tuple[str, ...] = ("", "na", "n/a", "null", "none", "-", "--")
    #: Whether to strip surrounding whitespace before anything else. On by
    #: default: a trailing space in a CSV is almost never meaningful, and when
    #: it is, the caller says so.
    strip: bool = True
    description: str = ""

    def __post_init__(self) -> None:
        self.null_values = tuple(value.lower() for value in self.null_values)

    # -- the pipeline ----------------------------------------------------

    def is_empty(self, text: str) -> bool:
        return text.strip().lower() in self.null_values

    def parse(self, text: str) -> Coerced:
        """Run the whole pipeline for one cell."""
        if self.strip:
            text = text.strip()
        if self.is_empty(text):
            if self.required:
                return None, "is required but empty"
            return self.default, None
        value, problem = self.coerce(text)
        if problem is not None:
            return None, problem
        return self.check(value)

    def coerce(self, text: str) -> Coerced:  # pragma: no cover - overridden
        return text, None

    def check(self, value: Any) -> Coerced:
        """Constraints that apply after a value exists."""
        return value, None

    # -- reporting ---------------------------------------------------------

    @property
    def type_name(self) -> str:
        return type(self).__name__.removesuffix("Field").lower() or "text"

    def describe(self) -> str:
        parts = [self.type_name]
        if not self.required:
            parts.append(f"optional, default {self.default!r}")
        parts.extend(self.constraints())
        return f"{self.name}: {', '.join(parts)}"

    def constraints(self) -> list[str]:
        return []


@dataclass
class TextField(Field):
    """Text, with length and pattern constraints."""

    min_length: int | None = None
    max_length: int | None = None
    pattern: str | None = None
    choices: tuple[str, ...] | None = None
    lower: bool = False
    upper: bool = False
    collapse_whitespace: bool = False

    def __post_init__(self) -> None:
        super().__post_init__()
        if self.lower and self.upper:
            raise SchemaError(
                f"{self.name or 'field'}: lower and upper are both set, so the "
                "value would depend on which ran last"
            )
        if (
            self.min_length is not None
            and self.max_length is not None
            and self.min_length > self.max_length
        ):
            raise SchemaError(
                f"{self.name or 'field'}: min_length {self.min_length} is above "
                f"max_length {self.max_length}, so nothing can satisfy both"
            )
        self._regex = re.compile(self.pattern) if self.pattern else None
        if self.choices is not None and not self.choices:
            raise SchemaError(
                f"{self.name or 'field'}: an empty choices list rejects every "
                "value; leave it out instead"
            )

    def coerce(self, text: str) -> Coerced:
        if self.collapse_whitespace:
            text = " ".join(text.split())
        if self.lower:
            text = text.lower()
        if self.upper:
            text = text.upper()
        return text, None

    def check(self, value: Any) -> Coerced:
        if self.min_length is not None and len(value) < self.min_length:
            return None, (
                f"is {len(value)} characters, below the minimum of "
                f"{self.min_length}"
            )
        if self.max_length is not None and len(value) > self.max_length:
            return None, (
                f"is {len(value)} characters, above the maximum of "
                f"{self.max_length}"
            )
        if self._regex is not None and not self._regex.fullmatch(value):
            return None, f"{value!r} does not match the pattern {self.pattern}"
        if self.choices is not None and value not in self.choices:
            return None, (
                f"{value!r} is not one of {', '.join(repr(c) for c in self.choices)}"
            )
        return value, None

    def constraints(self) -> list[str]:
        parts = []
        if self.min_length is not None or self.max_length is not None:
            parts.append(f"length {self.min_length or 0}..{self.max_length or ''}")
        if self.pattern:
            # Not repr(): it doubles the backslashes, so a schema printed for
            # whoever produces the file reads 'INV-\d{4}'.
            parts.append(f"matching {self.pattern}")
        if self.choices:
            parts.append(f"one of {', '.join(self.choices)}")
        return parts


@dataclass
class _Numeric(Field):
    """Shared bounds for the numeric fields."""

    minimum: Any = None
    maximum: Any = None
    #: Thousands separators to drop. Files exported from spreadsheets have
    #: them, and refusing "1,234" as not-a-number is technically right and
    #: practically useless.
    thousands: tuple[str, ...] = (",", " ", "_")

    def __post_init__(self) -> None:
        super().__post_init__()
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise SchemaError(
                f"{self.name or 'field'}: minimum {self.minimum} is above "
                f"maximum {self.maximum}, so nothing can satisfy both"
            )

    def clean(self, text: str) -> str:
        for separator in self.thousands:
            text = text.replace(separator, "")
        return text

    def check(self, value: Any) -> Coerced:
        if self.minimum is not None and value < self.minimum:
            return None, f"{value} is below the minimum of {self.minimum}"
        if self.maximum is not None and value > self.maximum:
            return None, f"{value} is above the maximum of {self.maximum}"
        return value, None

    def constraints(self) -> list[str]:
        if self.minimum is None and self.maximum is None:
            return []
        low = "" if self.minimum is None else str(self.minimum)
        high = "" if self.maximum is None else str(self.maximum)
        return [f"range {low}..{high}"]


@dataclass
class IntegerField(_Numeric):
    """Whole numbers. A value with a decimal part is refused, not truncated."""

    def coerce(self, text: str) -> Coerced:
        cleaned = self.clean(text)
        try:
            return int(cleaned), None
        except ValueError:
            pass
        # "4.0" is a whole number written by a spreadsheet; "4.5" is not, and
        # silently truncating it would turn a data error into a wrong total.
        try:
            as_float = float(cleaned)
        except ValueError:
            return None, f"{text!r} is not a whole number"
        if as_float.is_integer():
            return int(as_float), None
        return None, (
            f"{text!r} has a fractional part; truncating it would turn a "
            "data error into a wrong total"
        )


@dataclass
class FloatField(_Numeric):
    """Floating point, with the non-finite values refused by default."""

    allow_infinity: bool = False
    allow_nan: bool = False

    def coerce(self, text: str) -> Coerced:
        import math

        try:
            value = float(self.clean(text))
        except ValueError:
            return None, f"{text!r} is not a number"
        if math.isnan(value) and not self.allow_nan:
            return None, (
                "is not-a-number, which compares false against everything "
                "including itself and silently poisons every total it reaches"
            )
        if math.isinf(value) and not self.allow_infinity:
            return None, "is infinite"
        return value, None


@dataclass
class DecimalField(_Numeric):
    """Exact decimals. For money, where float is wrong by construction."""

    places: int | None = None

    def coerce(self, text: str) -> Coerced:
        cleaned = self.clean(text)
        try:
            value = Decimal(cleaned)
        except InvalidOperation:
            return None, f"{text!r} is not a decimal number"
        if not value.is_finite():
            return None, f"{text!r} is not a finite number"
        if self.places is not None:
            exponent = value.as_tuple().exponent
            if isinstance(exponent, int) and -exponent > self.places:
                return None, (
                    f"has {-exponent} decimal places, more than the "
                    f"{self.places} allowed"
                )
        return value, None

    def constraints(self) -> list[str]:
        parts = super().constraints()
        if self.places is not None:
            parts.append(f"{self.places} decimal places")
        return parts


@dataclass
class BooleanField(Field):
    """Booleans, from the spellings files actually contain."""

    true_values: tuple[str, ...] = ("true", "t", "yes", "y", "1", "on")
    false_values: tuple[str, ...] = ("false", "f", "no", "n", "0", "off")

    def __post_init__(self) -> None:
        super().__post_init__()
        self.true_values = tuple(v.lower() for v in self.true_values)
        self.false_values = tuple(v.lower() for v in self.false_values)
        both = set(self.true_values) & set(self.false_values)
        if both:
            raise SchemaError(
                f"{self.name or 'field'}: {', '.join(sorted(both))} "
                "appears in both true_values and false_values"
            )
        # "0" is a common null marker and a common false; a field cannot treat
        # one spelling as both without the result depending on check order.
        overlap = (set(self.true_values) | set(self.false_values)) & set(
            self.null_values
        )
        if overlap:
            raise SchemaError(
                f"{self.name or 'field'}: {', '.join(sorted(overlap))} counts "
                "as both a null value and a boolean; the result would depend "
                "on which check ran first"
            )

    def coerce(self, text: str) -> Coerced:
        lowered = text.lower()
        if lowered in self.true_values:
            return True, None
        if lowered in self.false_values:
            return False, None
        return None, (
            f"{text!r} is not a yes or a no (expected one of "
            f"{', '.join(self.true_values + self.false_values)})"
        )


@dataclass
class DateField(Field):
    """Dates, from an explicit list of formats tried in order.

    No guessing: 03/04/2024 is two different dates on two continents, and a
    parser that picks one silently is worse than one that asks.
    """

    formats: tuple[str, ...] = ("%Y-%m-%d",)
    minimum: date | None = None
    maximum: date | None = None

    def __post_init__(self) -> None:
        super().__post_init__()
        if not self.formats:
            raise SchemaError(
                f"{self.name or 'field'}: a date field needs at least one "
                "format; guessing would read 03/04/2024 as two different dates"
            )
        if (
            self.minimum is not None
            and self.maximum is not None
            and self.minimum > self.maximum
        ):
            raise SchemaError(
                f"{self.name or 'field'}: minimum {self.minimum} is after "
                f"maximum {self.maximum}"
            )

    def coerce(self, text: str) -> Coerced:
        for layout in self.formats:
            try:
                return datetime.strptime(text, layout).date(), None
            except ValueError:
                continue
        return None, (
            f"{text!r} is not a date in "
            f"{' or '.join(repr(f) for f in self.formats)}"
        )

    def check(self, value: Any) -> Coerced:
        if self.minimum is not None and value < self.minimum:
            return None, f"{value} is before {self.minimum}"
        if self.maximum is not None and value > self.maximum:
            return None, f"{value} is after {self.maximum}"
        return value, None

    def constraints(self) -> list[str]:
        parts = [f"format {' or '.join(self.formats)}"]
        if self.minimum or self.maximum:
            parts.append(f"between {self.minimum or ''} and {self.maximum or ''}")
        return parts


@dataclass
class DateTimeField(DateField):
    """Timestamps. Naive by default; ``timezone`` attaches one."""

    formats: tuple[str, ...] = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S")
    timezone: Any = None

    def coerce(self, text: str) -> Coerced:
        for layout in self.formats:
            try:
                value = datetime.strptime(text, layout)
            except ValueError:
                continue
            if self.timezone is not None and value.tzinfo is None:
                value = value.replace(tzinfo=self.timezone)
            return value, None
        return None, (
            f"{text!r} is not a timestamp in "
            f"{' or '.join(repr(f) for f in self.formats)}"
        )

    def check(self, value: Any) -> Coerced:
        """Bounds are compared as dates, since that is what they are."""
        as_date = value.date()
        if self.minimum is not None and as_date < self.minimum:
            return None, f"{value} is before {self.minimum}"
        if self.maximum is not None and as_date > self.maximum:
            return None, f"{value} is after {self.maximum}"
        return value, None


@dataclass
class TimeField(Field):
    """Times of day."""

    formats: tuple[str, ...] = ("%H:%M:%S", "%H:%M")

    def coerce(self, text: str) -> Coerced:
        for layout in self.formats:
            try:
                return datetime.strptime(text, layout).time(), None
            except ValueError:
                continue
        return None, (
            f"{text!r} is not a time in "
            f"{' or '.join(repr(f) for f in self.formats)}"
        )


@dataclass
class EnumField(Field):
    """A fixed set of values, optionally mapped to something else.

    Separate from ``TextField(choices=...)`` because the mapping is the point:
    a file says "shipped" and the application wants its own constant.
    """

    values: Mapping[str, Any] | Sequence[str] = ()
    case_sensitive: bool = False

    def __post_init__(self) -> None:
        super().__post_init__()
        if not self.values:
            raise SchemaError(
                f"{self.name or 'field'}: an enum needs values"
            )
        if isinstance(self.values, Mapping):
            pairs = list(self.values.items())
        else:
            pairs = [(value, value) for value in self.values]
        if not self.case_sensitive:
            keys = [str(key).lower() for key, _ in pairs]
            duplicates = {key for key in keys if keys.count(key) > 1}
            if duplicates:
                raise SchemaError(
                    f"{self.name or 'field'}: {', '.join(sorted(duplicates))} "
                    "appears more than once once case is ignored; either the "
                    "duplicate is a mistake or the field is case sensitive"
                )
            pairs = [(str(key).lower(), value) for key, value in pairs]
        self._mapping = dict(pairs)

    def coerce(self, text: str) -> Coerced:
        key = text if self.case_sensitive else text.lower()
        if key in self._mapping:
            return self._mapping[key], None
        return None, (
            f"{text!r} is not one of "
            f"{', '.join(sorted(repr(k) for k in self._mapping))}"
        )

    def constraints(self) -> list[str]:
        return [f"one of {', '.join(sorted(self._mapping))}"]
