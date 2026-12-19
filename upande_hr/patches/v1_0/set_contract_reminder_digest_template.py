from upande_hr.install import set_default_email_template


def execute():
	# Seeds "Contract Expiry Reminder Digest" if missing, and selects it only where the old
	# per-contract "Contract Expiry Reminder" (or nothing) is selected.
	set_default_email_template()
