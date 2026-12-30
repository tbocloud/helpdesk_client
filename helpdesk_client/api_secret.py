# Copyright (c) 2026, Quark Cyber Systems FZC and contributors
# For license information, please see license.txt

"""Checking a user's API secret on every Frappe version.

Newer Frappe 16 releases keep only a hash of a user's API secret, so it can be
checked but never read back. Older releases keep it encrypted. Ask Frappe's own
check when it has one, and compare with the stored secret when it does not.
"""

import hmac

from frappe.utils import password


def is_valid_api_secret(user: str, api_secret: str | None) -> bool:
	"""Whether `api_secret` is the current API secret of `user`."""
	if not api_secret:
		return False

	check_api_secret = getattr(password, "check_api_secret", None)
	if check_api_secret:
		return bool(check_api_secret(user, api_secret))

	stored = password.get_decrypted_password("User", user, "api_secret", raise_exception=False)
	return bool(stored) and hmac.compare_digest(stored.encode(), api_secret.encode())
