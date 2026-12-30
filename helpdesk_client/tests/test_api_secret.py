# Copyright (c) 2026, Quark Cyber Systems FZC and contributors
# For license information, please see license.txt

import unittest
from unittest.mock import patch

from helpdesk_client import api_secret

PASSWORD = "helpdesk_client.api_secret.password"


class OldFrappe:
	"""Keeps the secret encrypted and has no check of its own."""

	def __init__(self, stored):
		self.stored = stored

	def get_decrypted_password(self, *args, **kwargs):
		return self.stored


class NewFrappe:
	"""Keeps only a hash: the secret can be checked, not read."""

	def check_api_secret(self, user, secret):
		return (user, secret) == ("support@example.com", "right")

	def get_decrypted_password(self, *args, **kwargs):
		return None


class TestApiSecret(unittest.TestCase):
	def check(self, frappe_password, secret):
		with patch(PASSWORD, frappe_password):
			return api_secret.is_valid_api_secret("support@example.com", secret)

	def test_a_hashed_secret_is_checked_by_frappe(self):
		self.assertTrue(self.check(NewFrappe(), "right"))
		self.assertFalse(self.check(NewFrappe(), "wrong"))

	def test_an_encrypted_secret_is_compared(self):
		self.assertTrue(self.check(OldFrappe("right"), "right"))
		self.assertFalse(self.check(OldFrappe("right"), "wrong"))
		self.assertFalse(self.check(OldFrappe("right"), "wröng"))

	def test_nothing_stored_or_given_is_refused(self):
		self.assertFalse(self.check(OldFrappe(None), "right"))
		self.assertFalse(self.check(OldFrappe(None), ""))
		self.assertFalse(self.check(NewFrappe(), None))
