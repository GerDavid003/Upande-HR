# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Retired: a no-op.

This used to add permlevel-2 DocPerm rows on Employee so HR Manager could edit the
Contract History table. The table is now read-only, filled from Employee Contracts and
back at permlevel 0, and remove_contract_type deletes those rows.

It stays in patches.txt because it has already run on live. Anywhere else, adding rows
that a later patch removes would only leave Employee with a Custom DocPerm copy of its
standard permissions.
"""


def execute():
	return
