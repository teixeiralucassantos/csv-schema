"""Declarative schemas for tabular data: typed coercion and every error at once."""

from .fields import (
    BooleanField,
    DateField,
    DateTimeField,
    DecimalField,
    EnumField,
    Field,
    FloatField,
    IntegerField,
    SchemaError,
    TextField,
    TimeField,
)
from .schema import Error, Report, Row, Rule, Schema

__version__ = "0.1.0"

__all__ = [
    "BooleanField",
    "DateField",
    "DateTimeField",
    "DecimalField",
    "EnumField",
    "Error",
    "Field",
    "FloatField",
    "IntegerField",
    "Report",
    "Row",
    "Rule",
    "Schema",
    "SchemaError",
    "TextField",
    "TimeField",
]
