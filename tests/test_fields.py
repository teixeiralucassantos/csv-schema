"""Field types: emptiness, coercion, constraints."""

from datetime import date, datetime, time, timezone
from decimal import Decimal

import pytest

from csv_schema import (
    BooleanField,
    DateField,
    DateTimeField,
    DecimalField,
    EnumField,
    FloatField,
    IntegerField,
    SchemaError,
    TextField,
    TimeField,
)


def ok(field, text):
    value, problem = field.parse(text)
    assert problem is None, problem
    return value


def bad(field, text):
    value, problem = field.parse(text)
    assert problem is not None, f"{text!r} was accepted as {value!r}"
    return problem


class TestEmptiness:
    def test_a_required_field_refuses_an_empty_cell(self):
        assert "is required but empty" in bad(TextField(name="a"), "")

    def test_whitespace_counts_as_empty(self):
        assert "required" in bad(TextField(name="a"), "   ")

    @pytest.mark.parametrize("text", ["NA", "n/a", "NULL", "none", "-", "--"])
    def test_the_usual_null_markers_count_as_empty(self, text):
        """Files from real systems write all of these."""
        assert ok(TextField(name="a", required=False, default="?"), text) == "?"

    def test_an_optional_field_returns_its_default(self):
        assert ok(IntegerField(name="a", required=False, default=0), "") == 0

    def test_the_default_is_none_unless_given(self):
        assert ok(TextField(name="a", required=False), "") is None

    def test_null_markers_can_be_replaced(self):
        field = TextField(name="a", required=False, null_values=("",))
        assert ok(field, "NA") == "NA"

    def test_stripping_is_on_by_default(self):
        assert ok(TextField(name="a"), "  x  ") == "x"

    def test_stripping_can_be_turned_off(self):
        assert ok(TextField(name="a", strip=False), " x ") == " x "


class TestText:
    def test_length_bounds(self):
        field = TextField(name="a", min_length=2, max_length=4)
        assert ok(field, "abc") == "abc"
        assert "below the minimum of 2" in bad(field, "a")
        assert "above the maximum of 4" in bad(field, "abcde")

    def test_the_message_says_the_actual_length(self):
        assert "is 5 characters" in bad(TextField(name="a", max_length=4), "abcde")

    def test_a_pattern_must_match_the_whole_value(self):
        field = TextField(name="a", pattern=r"[a-z]+")
        assert ok(field, "abc") == "abc"
        assert "does not match" in bad(field, "abc1")

    def test_choices(self):
        field = TextField(name="a", choices=("new", "old"))
        assert ok(field, "new") == "new"
        assert "is not one of 'new', 'old'" in bad(field, "mid")

    def test_case_folding(self):
        assert ok(TextField(name="a", lower=True), "ABC") == "abc"
        assert ok(TextField(name="a", upper=True), "abc") == "ABC"

    def test_whitespace_can_be_collapsed(self):
        field = TextField(name="a", collapse_whitespace=True)
        assert ok(field, "a   b\tc") == "a b c"

    def test_folding_runs_before_the_pattern(self):
        """Otherwise a lowercase pattern never matches an uppercase file."""
        field = TextField(name="a", lower=True, pattern=r"[a-z]+")
        assert ok(field, "ABC") == "abc"

    def test_both_cases_at_once_is_refused(self):
        with pytest.raises(SchemaError, match="which ran last"):
            TextField(name="a", lower=True, upper=True)

    def test_impossible_length_bounds_are_refused(self):
        with pytest.raises(SchemaError, match="nothing can satisfy both"):
            TextField(name="a", min_length=5, max_length=2)

    def test_empty_choices_are_refused(self):
        with pytest.raises(SchemaError, match="rejects every value"):
            TextField(name="a", choices=())


class TestInteger:
    def test_whole_numbers(self):
        assert ok(IntegerField(name="a"), "42") == 42
        assert ok(IntegerField(name="a"), "-7") == -7

    def test_a_spreadsheet_whole_number_is_accepted(self):
        """'4.0' is a whole number written by a spreadsheet."""
        assert ok(IntegerField(name="a"), "4.0") == 4

    def test_a_fractional_value_is_refused_not_truncated(self):
        """Truncating would turn a data error into a wrong total."""
        assert "fractional part" in bad(IntegerField(name="a"), "4.5")

    def test_thousands_separators_are_dropped(self):
        """Refusing '1,234' is technically right and practically useless."""
        assert ok(IntegerField(name="a"), "1,234") == 1234
        assert ok(IntegerField(name="a"), "1 234") == 1234

    def test_text_is_refused(self):
        assert "not a whole number" in bad(IntegerField(name="a"), "twelve")

    def test_bounds(self):
        field = IntegerField(name="a", minimum=1, maximum=10)
        assert ok(field, "5") == 5
        assert "below the minimum of 1" in bad(field, "0")
        assert "above the maximum of 10" in bad(field, "11")

    def test_impossible_bounds_are_refused(self):
        with pytest.raises(SchemaError, match="nothing can satisfy both"):
            IntegerField(name="a", minimum=10, maximum=1)


class TestFloat:
    def test_numbers(self):
        assert ok(FloatField(name="a"), "1.5") == 1.5
        assert ok(FloatField(name="a"), "1e3") == 1000.0

    def test_not_a_number_is_refused_by_default(self):
        """It compares false against everything, itself included, and
        silently poisons every total it reaches."""
        assert "not-a-number" in bad(FloatField(name="a"), "nan")

    def test_infinity_is_refused_by_default(self):
        assert "is infinite" in bad(FloatField(name="a"), "inf")

    def test_both_can_be_allowed(self):
        import math

        assert math.isnan(ok(FloatField(name="a", allow_nan=True), "nan"))
        assert math.isinf(ok(FloatField(name="a", allow_infinity=True), "inf"))

    def test_text_is_refused(self):
        assert "not a number" in bad(FloatField(name="a"), "x")


class TestDecimal:
    def test_exact_values(self):
        assert ok(DecimalField(name="a"), "1.23") == Decimal("1.23")

    def test_the_value_is_not_a_float(self):
        """For money, float is wrong by construction."""
        assert isinstance(ok(DecimalField(name="a"), "0.1"), Decimal)
        assert ok(DecimalField(name="a"), "0.1") + ok(
            DecimalField(name="a"), "0.2"
        ) == Decimal("0.3")

    def test_place_limits(self):
        field = DecimalField(name="a", places=2)
        assert ok(field, "1.23") == Decimal("1.23")
        assert "has 3 decimal places" in bad(field, "1.234")

    def test_fewer_places_are_fine(self):
        assert ok(DecimalField(name="a", places=2), "1.2") == Decimal("1.2")

    def test_trailing_zeros_are_kept(self):
        """A money column of 10.00 should not print as 10."""
        assert str(ok(DecimalField(name="a"), "10.00")) == "10.00"

    def test_thousands_separators(self):
        assert ok(DecimalField(name="a"), "1,234.50") == Decimal("1234.50")

    def test_text_is_refused(self):
        assert "not a decimal number" in bad(DecimalField(name="a"), "x")

    def test_non_finite_is_refused(self):
        assert "not a finite number" in bad(DecimalField(name="a"), "Infinity")


class TestBoolean:
    @pytest.mark.parametrize("text", ["true", "T", "yes", "Y", "1", "ON"])
    def test_the_spellings_of_yes(self, text):
        assert ok(BooleanField(name="a"), text) is True

    @pytest.mark.parametrize("text", ["false", "F", "no", "N", "0", "OFF"])
    def test_the_spellings_of_no(self, text):
        assert ok(BooleanField(name="a"), text) is False

    def test_anything_else_lists_what_is_accepted(self):
        problem = bad(BooleanField(name="a"), "maybe")
        assert "not a yes or a no" in problem and "yes" in problem

    def test_a_spelling_in_both_lists_is_refused(self):
        with pytest.raises(SchemaError, match="both true_values"):
            BooleanField(name="a", true_values=("y",), false_values=("y",))

    def test_a_spelling_that_is_also_a_null_marker_is_refused(self):
        """'0' is a common null marker and a common false; the result would
        otherwise depend on which check ran first."""
        with pytest.raises(SchemaError, match="which check ran first"):
            BooleanField(name="a", null_values=("", "0"))


class TestDate:
    def test_an_explicit_format(self):
        assert ok(DateField(name="a"), "2024-03-07") == date(2024, 3, 7)

    def test_formats_are_tried_in_order(self):
        field = DateField(name="a", formats=("%Y-%m-%d", "%d/%m/%Y"))
        assert ok(field, "07/03/2024") == date(2024, 3, 7)

    def test_an_unlisted_format_is_refused(self):
        """03/04/2024 is two different dates on two continents."""
        assert "is not a date in" in bad(DateField(name="a"), "03/07/2024")

    def test_the_message_lists_the_accepted_formats(self):
        field = DateField(name="a", formats=("%Y-%m-%d", "%d/%m/%Y"))
        assert "'%Y-%m-%d' or '%d/%m/%Y'" in bad(field, "x")

    def test_bounds(self):
        field = DateField(name="a", minimum=date(2024, 1, 1), maximum=date(2024, 12, 31))
        assert ok(field, "2024-06-01") == date(2024, 6, 1)
        assert "is before 2024-01-01" in bad(field, "2023-12-31")
        assert "is after 2024-12-31" in bad(field, "2025-01-01")

    def test_a_date_field_with_no_format_is_refused(self):
        with pytest.raises(SchemaError, match="needs at least one format"):
            DateField(name="a", formats=())

    def test_impossible_bounds_are_refused(self):
        with pytest.raises(SchemaError, match="is after maximum"):
            DateField(name="a", minimum=date(2024, 2, 1), maximum=date(2024, 1, 1))

    def test_an_impossible_calendar_date_is_refused(self):
        assert "not a date" in bad(DateField(name="a"), "2024-02-31")


class TestDateTime:
    def test_both_default_formats(self):
        field = DateTimeField(name="a")
        assert ok(field, "2024-03-07 09:30:00") == datetime(2024, 3, 7, 9, 30)
        assert ok(field, "2024-03-07T09:30:00") == datetime(2024, 3, 7, 9, 30)

    def test_naive_by_default(self):
        assert ok(DateTimeField(name="a"), "2024-03-07 09:30:00").tzinfo is None

    def test_a_timezone_can_be_attached(self):
        field = DateTimeField(name="a", timezone=timezone.utc)
        assert ok(field, "2024-03-07 09:30:00").tzinfo is timezone.utc

    def test_bounds_compare_as_dates(self):
        field = DateTimeField(name="a", minimum=date(2024, 3, 7))
        assert ok(field, "2024-03-07 00:00:00")
        assert "is before" in bad(field, "2024-03-06 23:59:59")


class TestTime:
    def test_with_and_without_seconds(self):
        assert ok(TimeField(name="a"), "09:30:15") == time(9, 30, 15)
        assert ok(TimeField(name="a"), "09:30") == time(9, 30)

    def test_anything_else_is_refused(self):
        assert "is not a time" in bad(TimeField(name="a"), "half nine")


class TestEnum:
    def test_a_list_maps_to_itself(self):
        assert ok(EnumField(name="a", values=["new", "old"]), "new") == "new"

    def test_a_mapping_translates(self):
        """A file says 'shipped' and the application wants its own constant."""
        field = EnumField(name="a", values={"shipped": 2, "new": 1})
        assert ok(field, "shipped") == 2

    def test_case_is_ignored_by_default(self):
        assert ok(EnumField(name="a", values={"new": 1}), "NEW") == 1

    def test_case_can_matter(self):
        field = EnumField(name="a", values={"New": 1}, case_sensitive=True)
        assert ok(field, "New") == 1
        assert "is not one of" in bad(field, "new")

    def test_an_unknown_value_lists_the_known_ones(self):
        problem = bad(EnumField(name="a", values=["new", "old"]), "mid")
        assert "'new'" in problem and "'old'" in problem

    def test_values_differing_only_in_case_are_refused(self):
        with pytest.raises(SchemaError, match="once case is ignored"):
            EnumField(name="a", values={"New": 1, "new": 2})

    def test_an_enum_with_no_values_is_refused(self):
        with pytest.raises(SchemaError, match="needs values"):
            EnumField(name="a", values=())


class TestDescribing:
    def test_a_field_describes_its_type_and_constraints(self):
        field = IntegerField(name="qty", minimum=1, maximum=99)
        assert field.describe() == "qty: integer, range 1..99"

    def test_a_pattern_is_shown_without_doubled_backslashes(self):
        """A pattern is shown as written: repr() doubles its backslashes,
        which no data provider should have to read."""
        field = TextField(name="n", pattern=r"INV-\d{4}")
        assert field.describe() == r"n: text, matching INV-\d{4}"
        assert r"the pattern INV-\d{4}" in bad(field, "x")

    def test_an_optional_field_says_so(self):
        field = TextField(name="note", required=False, default="")
        assert "optional, default ''" in field.describe()

    def test_the_type_name(self):
        assert DecimalField(name="a").type_name == "decimal"
        assert DateTimeField(name="a").type_name == "datetime"
