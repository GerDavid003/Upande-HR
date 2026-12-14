# Copyright (c) 2026, Upande and contributors
# For license information, please see license.txt

"""Retired: a no-op.

This used to fill the editable Contract History table from Contract Type, Contract
Start Date and Contract End Date. Contract Type is gone, and the table is now rebuilt
from Employee Contracts (see remove_contract_type and upande_hr.contracts.sync).

It stays in patches.txt because it has already run on live. On any other site there is
nothing left for it to do, and the fields it read no longer ship.
"""


def execute():
	return
