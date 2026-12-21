"""Reading files: headers, rows, every error at once, uniqueness, rules."""

import io
from datetime import date
from decimal import Decimal

import pytest

from csv_schema import (
    BooleanField,
    DateField,
    DecimalField,
    Error,
    IntegerField,
    Report,
    Row,
    Schema,
    SchemaError,
    TextField,
)

FIELDS = {
    "id": IntegerField(minimum=1),
    "name": TextField(min_length=1),
    "amount": DecimalField(places=2, minimum=0),
    "due": DateField(),
    "paid": BooleanField(required=False, default=False),
}

GOOD = """id,name,amount,due,paid
1,Ana,10.00,2024-03-07,yes
2,Rui,25.50,2024-03-08,no
"""


@pytest.fixture
def schema():
    return Schema(dict(FIELDS))


class TestDefining:
    def test_a_mapping_names_the_fields(self, schema):
        assert schema.columns == ["id", "name", "amount", "due", "paid"]

    def test_a_list_needs_explicit_names(self):
        schema = Schema([IntegerField(name="id"), TextField(name="n")])
        assert schema.columns == ["id", "n"]

    def test_a_list_field_without_a_name_is_refused(self):
        with pytest.raises(SchemaError, match="needs a name"):
            Schema([IntegerField()])

    def test_an_explicit_name_wins_over_the_key(self):
        schema = Schema({"id": IntegerField(name="order_id")})
        assert schema.columns == ["order_id"]

    def test_an_empty_schema_is_refused(self):
        with pytest.raises(SchemaError, match="at least one field"):
            Schema({})

    def test_a_duplicate_column_is_refused(self):
        with pytest.raises(SchemaError, match="declared twice"):
            Schema([IntegerField(name="id"), TextField(name="id")])

    def test_a_unique_constraint_on_an_unknown_column_is_refused(self):
        with pytest.raises(SchemaError, match="does not have: nope"):
            Schema({"id": IntegerField()}, unique=["nope"])

    def test_max_errors_must_be_positive(self):
        with pytest.raises(SchemaError, match="at least 1"):
            Schema({"id": IntegerField()}, max_errors=0)

    def test_required_columns(self, schema):
        assert schema.required_columns == ["id", "name", "amount", "due"]

    def test_describe_lists_everything(self):
        schema = Schema(dict(FIELDS), unique=["id"], rules=[lambda row: None])
        text = schema.describe()
        assert "5 columns" in text
        assert "id: integer, range 1.." in text
        assert "unique: id" in text
        assert "1 row rule(s)" in text


class TestReading:
    def test_a_good_file(self, schema):
        report = schema.read(GOOD)
        assert report.ok and bool(report)
        assert report.total == 2 and len(report.rows) == 2

    def test_values_are_coerced(self, schema):
        row = schema.read(GOOD).rows[0]
        assert row["id"] == 1
        assert row["amount"] == Decimal("10.00")
        assert row["due"] == date(2024, 3, 7)
        assert row["paid"] is True

    def test_a_row_knows_its_number(self, schema):
        """Counted as the file counts them: the header is row 1."""
        assert [row.number for row in schema.read(GOOD).rows] == [2, 3]

    def test_a_row_keeps_its_original_text(self, schema):
        assert schema.read(GOOD).rows[0].raw["amount"] == "10.00"

    def test_blank_lines_are_skipped(self, schema):
        report = schema.read(GOOD + "\n\n")
        assert report.ok and report.total == 2

    def test_blank_lines_can_be_counted(self, schema):
        report = schema.read(GOOD + "\n", skip_blank=False)
        assert not report.ok

    def test_an_empty_file_says_so(self, schema):
        report = schema.read("")
        assert "the file is empty" in str(report.errors[0])

    def test_a_header_only_file_is_fine(self, schema):
        report = schema.read("id,name,amount,due,paid\n")
        assert report.ok and report.total == 0

    def test_another_delimiter(self, schema):
        text = GOOD.replace(",", ";")
        assert schema.read(text, delimiter=";").ok

    def test_a_byte_order_mark_is_stripped(self, schema):
        """Exports carry one, and it otherwise becomes part of the first
        column name, which then appears to be missing."""
        assert schema.read("\ufeff" + GOOD).ok

    def test_surrounding_whitespace_in_the_header_is_stripped(self, schema):
        assert schema.read(GOOD.replace("id,name", " id , name ")).ok

    def test_reading_from_a_file_object(self, schema):
        assert schema.read(io.StringIO(GOOD)).ok

    def test_reading_from_a_path(self, schema, tmp_path):
        path = tmp_path / "f.csv"
        path.write_text(GOOD, encoding="utf-8")
        assert schema.read_file(path).ok


class TestHeaderChecks:
    def test_a_missing_required_column_is_reported(self, schema):
        report = schema.read("id,name,amount\n1,a,1.00\n")
        assert not report.ok
        assert any("due" in error.column for error in report.errors)

    def test_a_typo_is_suggested(self, schema):
        """A header typo is the most common reason a file fails to load, and
        'is missing' without a suggestion means comparing lists by eye."""
        report = schema.read("id,name,ammount,due,paid\n")
        assert "the file has 'ammount'" in str(report.errors[0])

    def test_header_problems_stop_before_any_row_is_read(self, schema):
        """Finding out after 40,000 rows that there is no amount column
        wastes the reader's time and buries the one message that matters."""
        text = "id,name,due,paid\n" + "1,a,2024-01-01,yes\n" * 100
        report = schema.read(text)
        assert report.total == 0
        assert len(report.errors) == 1

    def test_the_summary_of_a_header_failure_does_not_count_rows(self, schema):
        """Reporting '0 rows with problems' is true and misleading."""
        summary = schema.read("id,name,amount,paid\n").summary()
        assert "the header does not match the schema" in summary
        assert "no rows were read" in summary

    def test_a_missing_optional_column_is_allowed(self):
        """A field that is not required having no column at all is a
        legitimate case; demanding its header made 'optional column'
        impossible to express."""
        schema = Schema(
            {"id": IntegerField(), "note": TextField(required=False, default="")}
        )
        report = schema.read("id\n1\n2\n")
        assert report.ok
        assert [row["note"] for row in report.rows] == ["", ""]

    def test_extra_columns_are_allowed_by_default(self, schema):
        text = GOOD.replace("paid\n", "paid,extra\n").replace("yes\n", "yes,x\n")
        assert schema.read(text).ok

    def test_extra_columns_can_be_refused(self):
        schema = Schema({"id": IntegerField()}, allow_extra=False)
        report = schema.read("id,extra\n1,x\n")
        assert "not in the schema" in str(report.errors[0])

    def test_a_duplicated_header_is_refused(self):
        """Only one of them could ever be read."""
        schema = Schema({"id": IntegerField()})
        report = schema.read("id,id\n1,2\n")
        assert "appears 2 times in the header" in str(report.errors[0])

    def test_header_checking_can_be_turned_off(self):
        schema = Schema(
            {"id": IntegerField(), "gone": TextField()}, require_all=False
        )
        report = schema.read("id\n1\n")
        assert not report.ok  # the row is short, which is a row-level problem
        assert all(error.row > 0 for error in report.errors)


class TestEveryErrorAtOnce:
    def test_all_problems_in_one_row_are_reported(self, schema):
        """Not the first: whoever produced the file wants one list."""
        report = schema.read("id,name,amount,due,paid\nx,,nope,never,maybe\n")
        assert {error.column for error in report.errors} == {
            "id", "name", "amount", "due", "paid"
        }

    def test_all_problems_across_rows_are_reported(self, schema):
        text = (
            "id,name,amount,due,paid\n"
            "x,Ana,1.00,2024-01-01,yes\n"
            "2,Rui,y,2024-01-01,yes\n"
            "3,Sam,1.00,z,yes\n"
        )
        report = schema.read(text)
        assert [error.row for error in report.errors] == [2, 3, 4]

    def test_a_failing_row_is_not_in_the_results(self, schema):
        report = schema.read(GOOD + "x,Ana,1.00,2024-01-01,yes\n")
        assert len(report.rows) == 2
        assert report.total == 3

    def test_the_counts_distinguish_rows_from_problems(self, schema):
        report = schema.read("id,name,amount,due,paid\nx,,y,z,maybe\n")
        assert report.total == 1
        assert report.failed == 1
        assert len(report.errors) == 5

    def test_errors_are_capped(self):
        """A file with the wrong delimiter should not produce forty thousand
        messages."""
        schema = Schema({"id": IntegerField()}, max_errors=10)
        report = schema.read("id\n" + "x\n" * 100)
        assert len(report.errors) == 10
        assert report.truncated

    def test_an_error_carries_the_offending_text(self, schema):
        report = schema.read("id,name,amount,due,paid\nx,a,1.00,2024-01-01,y\n")
        assert report.errors[0].value == "x"

    def test_an_error_prints_where_it_was(self, schema):
        report = schema.read("id,name,amount,due,paid\nx,a,1.00,2024-01-01,y\n")
        assert str(report.errors[0]).startswith("row 2, column 'id':")

    def test_errors_group_by_column(self, schema):
        """One column with 4,000 bad dates is one mistake in one export."""
        text = "id,name,amount,due,paid\n" + "1,a,1.00,nope,yes\n" * 5
        grouped = schema.read(text).errors_by_column()
        assert list(grouped) == ["due"]
        assert len(grouped["due"]) == 5

    def test_the_summary_collapses_repeated_messages(self, schema):
        text = "id,name,amount,due,paid\n" + "1,a,1.00,nope,yes\n" * 50
        summary = schema.read(text).summary()
        assert summary.count("is not a date") == 1
        assert "50 rows, 50 with problems" in summary

    def test_the_summary_of_a_clean_file(self, schema):
        assert schema.read(GOOD).summary() == "2 rows, no problems"

    def test_raise_if_failed_is_opt_in(self, schema):
        schema.read(GOOD).raise_if_failed()
        with pytest.raises(SchemaError, match="with problems"):
            schema.read("id,name,amount,due,paid\nx,a,1,2024-01-01,y\n").raise_if_failed()


class TestRaggedRows:
    def test_a_short_row_says_so(self, schema):
        """Distinct from an empty cell, which is what makes it findable."""
        report = schema.read("id,name,amount,due,paid\n1,Ana\n")
        messages = [error.message for error in report.errors]
        assert any("the row is short" in message for message in messages)

    def test_a_short_row_still_reports_every_missing_column(self, schema):
        report = schema.read("id,name,amount,due,paid\n1,Ana\n")
        assert {error.column for error in report.errors} == {"amount", "due"}

    def test_a_long_row_warns_about_the_delimiter(self, schema):
        """An unquoted delimiter is almost always the cause."""
        report = schema.read("id,name,amount,due,paid\n1,Ana,1.00,2024-01-01,yes,oops\n")
        assert "unquoted delimiter" in str(report.errors[0])

    def test_a_quoted_delimiter_is_fine(self, schema):
        report = schema.read('id,name,amount,due,paid\n1,"Ana, Ltd",1.00,2024-01-01,yes\n')
        assert report.ok
        assert report.rows[0]["name"] == "Ana, Ltd"


class TestUniqueness:
    def test_a_duplicate_is_reported_with_the_first_row(self):
        schema = Schema({"id": IntegerField(), "n": TextField()}, unique=["id"])
        report = schema.read("id,n\n1,a\n2,b\n1,c\n")
        assert "already appeared on row 2" in str(report.errors[0])
        assert report.errors[0].row == 4

    def test_the_duplicate_row_is_left_out(self):
        schema = Schema({"id": IntegerField(), "n": TextField()}, unique=["id"])
        report = schema.read("id,n\n1,a\n1,b\n")
        assert len(report.rows) == 1

    def test_a_composite_key(self):
        schema = Schema(
            {"a": TextField(), "b": TextField()}, unique=[("a", "b")]
        )
        assert schema.read("a,b\nx,1\nx,2\ny,1\n").ok
        assert not schema.read("a,b\nx,1\nx,1\n").ok

    def test_empty_optional_values_are_not_duplicates(self):
        """SQL treats NULLs as distinct in a unique index, and a file with two
        blank optional references is normal."""
        schema = Schema(
            {"id": IntegerField(), "ref": TextField(required=False)}, unique=["ref"]
        )
        assert schema.read("id,ref\n1,\n2,\n3,x\n").ok

    def test_uniqueness_is_checked_on_coerced_values(self):
        """'1' and '01' are the same id, and comparing text would miss it."""
        schema = Schema({"id": IntegerField()}, unique=["id"])
        assert not schema.read("id\n1\n01\n").ok


class TestRules:
    def test_a_rule_can_refuse_a_row(self):
        def ends_after_it_starts(row):
            if row["end"] < row["start"]:
                return f"end {row['end']} is before start {row['start']}"
            return None

        schema = Schema(
            {"start": DateField(), "end": DateField()},
            rules=[ends_after_it_starts],
        )
        report = schema.read("start,end\n2024-01-02,2024-01-01\n")
        assert "is before start" in str(report.errors[0])

    def test_a_passing_rule_keeps_the_row(self):
        schema = Schema({"a": IntegerField()}, rules=[lambda row: None])
        assert schema.read("a\n1\n").ok

    def test_a_rule_does_not_run_on_a_row_that_failed_coercion(self):
        """It would be handed a row missing the value it checks."""
        ran = []

        def rule(row):
            ran.append(row.number)
            return None

        schema = Schema({"a": IntegerField()}, rules=[rule])
        schema.read("a\nx\n")
        assert ran == []

    def test_a_rule_error_belongs_to_the_row_not_a_column(self):
        schema = Schema({"a": IntegerField()}, rules=[lambda row: "no"])
        error = schema.read("a\n1\n").errors[0]
        assert error.column == ""
        assert str(error) == "row 2: no"


class TestRow:
    def test_access(self, schema):
        row = schema.read(GOOD).rows[0]
        assert row["id"] == 1
        assert row.get("nope", "d") == "d"
        assert "id" in row and "nope" not in row
        assert row.as_dict()["name"] == "Ana"


class TestWriting:
    def test_rows_are_written_in_schema_order(self, schema):
        report = schema.read(GOOD)
        out = io.StringIO()
        written = schema.write(report.rows, out, lineterminator="\n")
        assert written == 2
        lines = out.getvalue().splitlines()
        assert lines[0] == "id,name,amount,due,paid"
        assert lines[1] == "1,Ana,10.00,2024-03-07,True"

    def test_dicts_can_be_written_too(self, schema):
        out = io.StringIO()
        schema.write([{"id": 1, "name": "a", "amount": 1, "due": "x", "paid": 1}],
                     out, lineterminator="\n")
        assert out.getvalue().splitlines()[1] == "1,a,1,x,1"

    def test_extra_keys_are_ignored(self, schema):
        out = io.StringIO()
        schema.write([{"id": 1, "extra": "x"}], out, lineterminator="\n")
        assert "x" not in out.getvalue()

    def test_a_written_file_reads_back(self, schema):
        report = schema.read(GOOD)
        out = io.StringIO()
        schema.write(report.rows, out, lineterminator="\n")
        again = schema.read(out.getvalue())
        assert again.ok
        assert [row.as_dict() for row in again.rows] == [
            row.as_dict() for row in report.rows
        ]
