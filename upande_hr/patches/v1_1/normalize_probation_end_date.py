"""Make the Employee probation columns convertible before the fixture sync changes their type.

Some sites had hand-made probation fields on Employee (Customize Form, as Data) before
f5ae261 shipped them as fixtures. Their columns are still varchar and hold typed values such
as "31-12-2026" or "3 months". Fixtures sync after all patches, and MariaDB can't convert
those values when the sync runs `ALTER TABLE ... MODIFY`, so the migrate aborts with
"Cannot change field type in Employee". This patch rewrites each such value into a form the
ALTER accepts, or blanks it. Every value it cannot keep is logged in one Error Log entry
first, so nothing is lost silently.

Writes are raw parameterised UPDATEs: no doc saves, `modified` untouched. Re-running it
changes nothing. On a clean site (columns missing or already the right type) it is a no-op.

Dry run from a terminal:
    bench --site <site> execute \
        upande_hr.patches.v1_1.normalize_probation_end_date.normalize --kwargs "{'dry_run': True}"
"""

import re
from datetime import date
from decimal import Decimal, InvalidOperation

import frappe

TABLE = "tabEmployee"

# Target fieldtypes of the probation Custom Fields in fixtures/custom_field.json (f5ae261).
# Hardcoded rather than read from the fixture so the patch keeps doing what it was written to
# do if the fixture changes later. Employee-custom_probation_tab is a Tab Break: no column.
FIELDS = {
	"custom_probation_start_date": "Date",
	"custom_probation_period_days": "Int",
	"custom_probation_end_date": "Date",
}

# information_schema DATA_TYPE that Frappe's MariaDB type_map creates for each fieldtype.
TARGET_DATA_TYPE = {"Date": "date", "Int": "int", "Float": "decimal", "Check": "tinyint"}

# Only string columns need help. MariaDB converts between date/numeric types on its own.
STRING_DATA_TYPES = {"char", "varchar", "tinytext", "text", "mediumtext", "longtext"}

# Frappe makes Int/Float/Check columns NOT NULL DEFAULT 0, so the ALTER rejects a NULL there.
# Blank and unparseable numeric values become 0, which probation.py already reads as "not set".
NUMERIC_BLANK = "0"

INT_MAX = 2**31 - 1
FLOAT_LIMIT = Decimal(10) ** 12  # decimal(21,9): 12 integer digits

ISO_DATE = re.compile(r"^(\d{4})-(\d{1,2})-(\d{1,2})(?:[ T]\d{1,2}:\d{2}(?::\d{2}(?:\.\d+)?)?)?$")
LOCAL_DATE = re.compile(r"^(\d{1,2})([-/.])(\d{1,2})\2(\d{4})$")

INVALID = object()


def execute():
	normalize()


def normalize(dry_run=False):
	"""Normalise every probation column that is still a string column.

	Returns {"changes": [(employee, field, old, new)], "unparseable": [(employee, field, old)]}.
	Unparseable values are also included in "changes", with the blank they are set to.
	With dry_run nothing is written or logged.
	"""
	month_first = (frappe.db.get_single_value("System Settings", "date_format") or "").startswith("mm")
	changes, unparseable = [], []

	for fieldname, data_type in _columns_to_fix().items():
		fieldtype = FIELDS[fieldname]
		for name, old in frappe.db.sql(f"select name, `{fieldname}` from `{TABLE}`"):
			new = _normalise_value(old, fieldtype, month_first)
			if new is INVALID:
				unparseable.append((name, fieldname, old))
				new = None if fieldtype == "Date" else NUMERIC_BLANK
			if new != old:
				changes.append((name, fieldname, old, new))
		print(f"{TABLE}.{fieldname} is {data_type}, will become {fieldtype}")

	_report(changes, unparseable, dry_run)

	if not dry_run:
		if unparseable:
			_log_unparseable(unparseable)
		for name, fieldname, _old, new in changes:
			frappe.db.sql(f"update `{TABLE}` set `{fieldname}` = %s where name = %s", (new, name))

	return {"changes": changes, "unparseable": unparseable}


def _columns_to_fix():
	"""{fieldname: current DATA_TYPE} for probation columns that exist and are string typed."""
	rows = frappe.db.sql(
		"""select column_name, data_type from information_schema.columns
		where table_schema = database() and table_name = %s and column_name in %s""",
		(TABLE, tuple(FIELDS)),
	)
	current = {column.lower(): data_type.lower() for column, data_type in rows}

	to_fix = {}
	for fieldname, fieldtype in FIELDS.items():
		data_type = current.get(fieldname)
		if not data_type or data_type == TARGET_DATA_TYPE[fieldtype]:
			continue
		if data_type in STRING_DATA_TYPES:
			to_fix[fieldname] = data_type
		else:
			print(f"{TABLE}.{fieldname} is {data_type}, not a string column; left to MariaDB")
	return to_fix


def _normalise_value(value, fieldtype, month_first):
	"""The value to store so the ALTER to `fieldtype` succeeds: a string, None or INVALID."""
	if fieldtype == "Date":
		return _parse_date(value, month_first)
	return _parse_number(value, fieldtype)


def _parse_date(value, month_first):
	"""ISO "YYYY-MM-DD", None for blank, or INVALID."""
	text = (value or "").strip()
	if not text:
		return None

	if match := ISO_DATE.match(text):
		year, month, day = match.group(1, 2, 3)
	elif match := LOCAL_DATE.match(text):
		first, second, year = match.group(1, 3, 4)
		month, day = (first, second) if month_first else (second, first)
	else:
		return INVALID

	try:
		return date(int(year), int(month), int(day)).isoformat()
	except ValueError:  # e.g. 31-02-2026
		return INVALID


def _parse_number(value, fieldtype):
	"""Canonical numeric string, NUMERIC_BLANK for blank/NULL, or INVALID."""
	text = (value or "").strip()
	if not text:
		return NUMERIC_BLANK

	try:
		number = Decimal(text)
	except InvalidOperation:
		return INVALID
	if not number.is_finite():
		return INVALID

	if fieldtype == "Int":
		if number != number.to_integral_value() or abs(number) > INT_MAX:
			return INVALID
		return str(int(number))
	if fieldtype == "Check":
		return str(int(number)) if number in (0, 1) else INVALID
	if abs(number) >= FLOAT_LIMIT:  # Float
		return INVALID
	return format(number.normalize(), "f")


def _report(changes, unparseable, dry_run):
	prefix = "[dry run] would set" if dry_run else "set"
	for name, fieldname, old, new in changes:
		print(f"{prefix} {name}.{fieldname}: {old!r} -> {new!r}")
	for name, fieldname, old in unparseable:
		print(f"unparseable {name}.{fieldname}: {old!r}")
	print(f"{len(changes)} value(s) to change, {len(unparseable)} unparseable")


def _log_unparseable(unparseable):
	lines = [f"{name}\t{fieldname}\t{old!r}" for name, fieldname, old in unparseable]
	frappe.log_error(
		title="Probation values blanked by migrate patch",
		message=(
			"upande_hr.patches.v1_1.normalize_probation_end_date could not parse these Employee "
			"values, so it blanked them (Date to NULL, Int/Float/Check to 0) to let the column "
			"type change go through. Original values, one per line (employee, field, value):\n\n"
			+ "\n".join(lines)
		),
		reference_doctype="Employee",
	)
