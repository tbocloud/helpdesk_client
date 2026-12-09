# Copyright (c) 2026, Quark Cyber Systems FZC and contributors
# For license information, please see license.txt

"""Stages, confirmation and visibility on the customer's own ticket."""

import json
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests.utils import FrappeTestCase
from frappe.utils import now_datetime

from helpdesk_client.helpdesk_client.doctype.support_ticket import support_ticket as api
from helpdesk_client.patches.v15_0_4 import backfill_raised_by_email
from helpdesk_client.utils.support import create_ticket

OWNER = "stages-owner@example.com"
RAISER = "stages-raiser@example.com"
STRANGER = "stages-stranger@example.com"


def make_user(email):
	"""A desk user, as the ERP's own staff are (test_hub_api.ensure_user)."""
	from helpdesk_client.tests.test_hub_api import ensure_user

	return ensure_user(email)


def delete_error_logs(method):
	# roll the test back first: this commit must carry nothing but the delete
	frappe.db.rollback()
	frappe.db.delete("Error Log", {"method": method})
	frappe.db.commit()  # the rows were committed outside the test's transaction - nosemgrep


def make_ticket(owner=OWNER, raised_by=RAISER, **values):
	"""A ticket `owner` created, raised for `raised_by` (both plain users without any role)."""
	frappe.set_user(owner)
	try:
		return frappe.get_doc(
			{
				"doctype": "Support Ticket",
				"subject": "Stage test",
				"description": "<p>Stage test</p>",
				"raised_by": raised_by,
				**values,
			}
		).insert(ignore_permissions=True)
	finally:
		frappe.set_user("Administrator")


class StageCase(FrappeTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		for email in (OWNER, RAISER, STRANGER):
			make_user(email)


class TestVisibility(StageCase):
	def test_the_owner_and_the_raiser_see_the_ticket_and_nobody_else(self):
		doc = make_ticket()
		for user in (OWNER, RAISER):
			self.assertIn(doc.name, frappe.get_list("Support Ticket", pluck="name", user=user), user)
			self.assertTrue(frappe.has_permission("Support Ticket", "read", doc, user=user), user)
		self.assertNotIn(doc.name, frappe.get_list("Support Ticket", pluck="name", user=STRANGER))
		self.assertFalse(frappe.has_permission("Support Ticket", "read", doc, user=STRANGER))
		self.assertIn(doc.name, frappe.get_list("Support Ticket", pluck="name", user="Administrator"))


class TestConfirmAndReopen(StageCase):
	def test_customer_endpoints_accept_post_only(self):
		for fn in (api.request_close, api.confirm_resolution, api.reopen):
			self.assertEqual(
				list(frappe.allowed_http_methods_for_whitelisted_func.get(fn) or ()), ["POST"], fn.__name__
			)

	def test_the_raiser_confirms_and_the_hub_is_asked_to_close(self):
		doc = make_ticket(stage="Resolved", status="Resolved")
		frappe.set_user(STRANGER)
		with self.assertRaises(frappe.PermissionError):
			api.confirm_resolution(doc.name)
		frappe.set_user(RAISER)
		self.assertEqual(api.confirm_resolution(doc.name, "Works now")["confirmation"], "Confirmed")
		doc.reload()
		self.assertEqual(doc.customer_confirmation, "Confirmed")
		self.assertEqual(doc.confirmation_note, "Works now")
		self.assertTrue(doc.confirmed_at)
		self.assertEqual(doc.close_requested, 1)

	def test_nothing_to_confirm_before_the_ticket_is_resolved(self):
		doc = make_ticket(stage="Working on it", status="Open")
		frappe.set_user(RAISER)
		with self.assertRaises(frappe.ValidationError):
			api.confirm_resolution(doc.name)

	def test_reopen_needs_a_note_and_is_counted(self):
		doc = make_ticket(stage="Resolved", status="Resolved", close_requested=1)
		frappe.set_user(OWNER)
		with self.assertRaises(frappe.ValidationError):
			api.reopen(doc.name, "	")
		self.assertEqual(api.reopen(doc.name, "The total is still wrong")["reopen_count"], 1)
		doc.reload()
		self.assertEqual(doc.customer_confirmation, "Reopened")
		self.assertEqual(doc.reopen_requested, 1)
		self.assertEqual(doc.close_requested, 0)
		self.assertEqual(doc.confirmation_note, "The total is still wrong")

	def test_the_raiser_may_ask_to_close(self):
		doc = make_ticket(status="Open")
		frappe.set_user(RAISER)
		self.assertEqual(api.request_close(doc.name), "ok")
		self.assertEqual(frappe.db.get_value("Support Ticket", doc.name, "close_requested"), 1)


class TestAskedAgainAfterEveryResolved(StageCase):
	"""Phase 23 B7: a second fix asks "Is it fixed?" again, on the form as in the chat."""

	def form(self, doc, user):
		frappe.set_user(user)
		try:
			doc = frappe.get_doc("Support Ticket", doc.name)
			doc.run_method("onload")
			return doc.get_onload().get("genie") or {}
		finally:
			frappe.set_user("Administrator")

	def hub_sends(self, doc, hub_ref, stage):
		from helpdesk_client import hub_api
		from helpdesk_client.support_user import get_support_user
		from helpdesk_client.tests.test_hub_api import ensure_user

		frappe.set_user(ensure_user(get_support_user(), roles=("System Manager",)))
		try:
			# the notice is not what this is about
			with patch.object(api, "notify_action_needed"), patch.object(api, "notify_stage_change"):
				hub_api.add_update(doc.name, hub_ref, stage, f"{stage} message")
		finally:
			frappe.set_user("Administrator")

	def test_a_second_fix_asks_again_on_the_form(self):
		doc = make_ticket(ticket_id="0042", status="Resolved", stage="Resolved")
		self.assertTrue(self.form(doc, RAISER)["confirm"])
		self.assertFalse(self.form(doc, STRANGER).get("confirm"))

		frappe.set_user(RAISER)
		api.reopen(doc.name, "The total is still wrong")
		self.assertFalse(self.form(doc, RAISER)["confirm"])
		self.assertTrue(self.form(doc, RAISER)["answered"])

		# the second fix arrives as a Resolved stage; TBO Support's status never left Resolved
		self.hub_sends(doc, "TBO-RUN-1:Resolved:2", "Resolved")
		again = self.form(doc, RAISER)
		self.assertTrue(again["confirm"], "the second fix did not ask again")
		self.assertFalse(again["answered"])

		frappe.set_user(RAISER)
		self.assertEqual(api.confirm_resolution(doc.name)["confirmation"], "Confirmed")
		self.assertFalse(self.form(doc, RAISER)["confirm"])

	def hub_sets(self, doc, **values):
		from helpdesk_client import hub_api
		from helpdesk_client.support_user import get_support_user
		from helpdesk_client.tests.test_hub_api import ensure_user

		frappe.set_user(ensure_user(get_support_user(), roles=("System Manager",)))
		try:
			with patch.object(api, "notify_action_needed"), patch.object(api, "notify_stage_change"):
				return hub_api.update_ticket(doc.name, values)
		finally:
			frappe.set_user("Administrator")

	def test_a_resolved_stage_through_update_ticket_asks_again_once(self):
		doc = make_ticket(ticket_id="0044", status="Resolved", stage="Resolved")
		frappe.set_user(RAISER)
		api.reopen(doc.name, "The total is still wrong")
		self.assertFalse(self.form(doc, RAISER)["confirm"])

		# TBO Support works on it and fixes it again, moving only the stage (the status stays Resolved)
		self.hub_sets(doc, stage="Working on it")
		self.assertFalse(self.form(doc, RAISER)["confirm"])
		self.assertEqual(self.hub_sets(doc, stage="Resolved")["applied"], ["stage"])
		again = self.form(doc, RAISER)
		self.assertTrue(again["confirm"], "the new fix did not ask again")
		self.assertFalse(again["answered"])

		# a retry applies nothing: neither the answer nor the reminder clock starts over
		frappe.db.set_value(
			"Support Ticket", doc.name, "confirmation_reminded_at", now_datetime(), update_modified=False
		)
		fields = ["last_synced", "confirmation_reminded_at"]
		before = frappe.db.get_value("Support Ticket", doc.name, fields)
		self.assertEqual(self.hub_sets(doc, stage="Resolved")["applied"], [])
		self.assertEqual(frappe.db.get_value("Support Ticket", doc.name, fields), before)

	def test_a_late_resolved_does_not_undo_a_fresh_confirmation(self):
		doc = make_ticket(ticket_id="0043", status="Resolved", stage="Working on it")
		frappe.set_user(RAISER)
		api.confirm_resolution(doc.name, "Works")
		self.hub_sends(doc, "TBO-RUN-2:Resolved:1", "Resolved")
		self.assertFalse(self.form(doc, RAISER)["confirm"])


class TestNotifications(StageCase):
	def test_a_new_stage_notifies_the_raiser(self):
		doc = make_ticket(ticket_id="0042")
		doc.stage = "Working on it"
		doc.stage_message = "We found what is happening."
		doc.save(ignore_permissions=True)
		log = frappe.get_all(
			"Notification Log",
			filters={"for_user": RAISER, "document_name": doc.name},
			fields=["subject", "email_content"],
			order_by="creation desc",
			limit=1,
		)[0]
		self.assertIn("Working on it", log.subject)
		self.assertIn("#0042", log.subject)
		self.assertEqual(log.email_content, "We found what is happening.")

	def test_the_same_stage_saved_again_is_quiet(self):
		doc = make_ticket(stage="Received", stage_message="Got it")
		before = frappe.db.count("Notification Log", {"for_user": RAISER, "document_name": doc.name})
		doc.handled_by = "TBO Copilot"
		doc.save(ignore_permissions=True)
		self.assertEqual(
			frappe.db.count("Notification Log", {"for_user": RAISER, "document_name": doc.name}), before
		)


class TestContextCapture(StageCase):
	def settings(self, fallback="it@customer.example"):
		settings = MagicMock()
		settings.enable_ticket_raising = 1
		settings.enable_session_replay = 0
		settings.fallback_contact_email = fallback
		return settings

	@patch("helpdesk_client.utils.support.frappe.get_cached_doc")
	def test_create_ticket_records_where_the_user_was(self, mock_settings):
		mock_settings.return_value = self.settings()
		method = f"sales_invoice.validate_{frappe.generate_hash(length=6)}"
		# Frappe keeps Error Logs through a rollback, so the test deletes its own
		self.addCleanup(delete_error_logs, method)
		frappe.get_doc({"doctype": "Error Log", "method": method, "error": "IndexError: boom"}).insert(
			ignore_permissions=True
		)
		name = create_ticket(
			"Invoice will not save",
			"<p>error</p>",
			page_route="Form/Sales Invoice/ACC-SINV-2026-00042",
			ref_doctype="Sales Invoice",
			ref_docname="ACC-SINV-2026-00042",
		)
		doc = frappe.get_doc("Support Ticket", name)
		self.assertEqual(doc.ref_doctype, "Sales Invoice")
		self.assertEqual(doc.ref_docname, "ACC-SINV-2026-00042")
		self.assertEqual(doc.page_route, "Form/Sales Invoice/ACC-SINV-2026-00042")
		self.assertIn("System Manager", json.loads(doc.user_roles))
		errors = json.loads(doc.error_logs)
		self.assertEqual(errors[0]["method"], method)
		self.assertTrue(any(app["app"] == "helpdesk_client" for app in json.loads(doc.code_identity)))
		# Administrator has no email address, so the site's fallback contact is used
		self.assertEqual(doc.raised_by_email, "it@customer.example")
		self.assertEqual(doc.raised_by_name, "Administrator")

	@patch("helpdesk_client.utils.support.frappe.get_cached_doc")
	def test_a_normal_user_is_their_own_contact(self, mock_settings):
		mock_settings.return_value = self.settings()
		frappe.set_user(RAISER)
		name = create_ticket("Mine", "<p>mine</p>")
		self.assertEqual(frappe.db.get_value("Support Ticket", name, "raised_by_email"), RAISER)

	def test_the_patch_fills_old_tickets(self):
		doc = make_ticket(raised_by=RAISER)
		frappe.db.set_value("Support Ticket", doc.name, {"raised_by_email": None, "raised_by_name": None})
		backfill_raised_by_email.execute()
		email, full_name = frappe.db.get_value(
			"Support Ticket", doc.name, ["raised_by_email", "raised_by_name"]
		)
		self.assertEqual(email, RAISER)
		self.assertEqual(full_name, "stages-raiser")
