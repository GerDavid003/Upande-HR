from upande_hr.install import update_legacy_reminder_days


def execute():
	# 30/14/7/0 -> 14/7/3/0, only if the site still has exactly the old default.
	update_legacy_reminder_days()
