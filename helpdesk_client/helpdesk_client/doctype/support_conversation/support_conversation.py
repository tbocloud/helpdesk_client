# Copyright (c) 2026, Quark Cyber Systems FZC and contributors
# For license information, please see license.txt

import frappe
from frappe.model.document import Document


class SupportConversation(Document):
	"""A chat with TBO Support's assistant from the Support button; the ticket it raised."""

	pass


def get_permission_query_conditions(user):
	user = user or frappe.session.user
	if "System Manager" in frappe.get_roles(user):
		return ""
	return f"`tabSupport Conversation`.`user` = {frappe.db.escape(user)}"


def has_permission(doc, ptype=None, user=None):
	"""A chat is its user's own, and System Managers'. Its ticket's other raiser and the colleagues who follow
	the ticket read it (as `chat.history` lets them), so they can open the files TBO Support sent in it."""
	user = user or frappe.session.user
	if user == "Administrator" or "System Manager" in frappe.get_roles(user):
		return True
	if doc.user == user:
		return True
	if (ptype or "read") != "read" or not doc.ticket or not frappe.db.exists("Support Ticket", doc.ticket):
		return False
	from helpdesk_client.helpdesk_client.doctype.support_ticket.support_ticket import is_follower, is_raiser

	ticket = frappe.get_doc("Support Ticket", doc.ticket)
	return is_raiser(ticket, user) or is_follower(ticket, user)
