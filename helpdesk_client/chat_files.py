# Copyright (c) 2026, Quark Cyber Systems FZC and contributors
# For license information, please see license.txt

"""Files TBO Support's people send to a chat (capability `chat_files`): pictures and PDFs only.

The hub posts them with the message (`hub_api.post_message(files=...)`), as the support user. This site
checks them again, all before it keeps any (the kind by the name and the first bytes, the size, how many),
and keeps them as private files attached to the chat, so the chat's user, and the colleagues who read that
ticket's chat, can open them. The chat shows a picture and links a PDF.
"""

import base64
import binascii
import os
import re

import frappe
from frappe import _
from frappe.utils.file_manager import get_max_file_size

CONVERSATION = "Support Conversation"
KINDS = {
	".png": "Image",
	".jpg": "Image",
	".jpeg": "Image",
	".gif": "Image",
	".webp": "Image",
	".pdf": "PDF",
}
MAX_FILES = 10
MAX_FILE_MB = 10
MAX_TOTAL_MB = 25
MB = 1024 * 1024


def kind_of(file_name: str, content: bytes) -> str | None:
	"""'Image' or 'PDF' when the name and the first bytes agree, else None (an SVG never: it can carry script)."""
	kind = KINDS.get(os.path.splitext(file_name or "")[1].lower())
	head = bytes(content[:16])
	if kind == "PDF":
		return kind if head.startswith(b"%PDF-") else None
	picture = head.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a")) or (
		head.startswith(b"RIFF") and head[8:12] == b"WEBP"
	)
	return kind if kind == "Image" and picture else None


def safe_name(name) -> str:
	"""The file's own name, without a folder or characters a file name should not have."""
	name = os.path.basename(str(name or "").replace("\\", "/")).strip()
	name = re.sub(r"[^\w\s.()-]", "_", name).strip(". ")
	stem, ext = os.path.splitext(name)
	return (stem[:100] or "file") + ext.lower()[:10]


def checked(files) -> list[tuple[str, bytes, str]]:
	"""The hub's files as (name, content, kind). One that breaks a rule refuses them all, so nothing is kept."""
	files = frappe.parse_json(files) if isinstance(files, str) else (files or [])
	if not isinstance(files, list):
		frappe.throw(_("files must be a list"))
	if len(files) > MAX_FILES:
		frappe.throw(_("At most {0} files in one message.").format(MAX_FILES))
	each = min(MAX_FILE_MB * MB, get_max_file_size())
	found, total = [], 0
	for item in files:
		if not isinstance(item, dict):
			frappe.throw(_("Each file must be an object."))
		name = safe_name(item.get("file_name"))
		encoded = str(item.get("content") or "")
		if len(encoded) > each * 4 // 3 + 4:
			frappe.throw(_("{0} is bigger than {1} MB.").format(name, each // MB))
		try:
			content = base64.b64decode(encoded, validate=True)
		except (binascii.Error, ValueError):
			frappe.throw(_("{0} could not be read.").format(name))
		if not content:
			frappe.throw(_("{0} is empty.").format(name))
		kind = kind_of(name, content)
		if not kind:
			frappe.throw(_("{0}: only pictures (PNG, JPG, GIF, WebP) and PDFs are taken.").format(name))
		if len(content) > each:
			frappe.throw(_("{0} is bigger than {1} MB.").format(name, each // MB))
		total += len(content)
		if total > MAX_TOTAL_MB * MB:
			frappe.throw(_("The files of one message are at most {0} MB together.").format(MAX_TOTAL_MB))
		found.append((name, content, kind))
	return found


def keep(conversation: str, files: list[tuple[str, bytes, str]]) -> list[dict]:
	"""Private files attached to the chat, as its messages list them."""
	kept = []
	for name, content, kind in files:
		file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": name,
				"content": content,
				"is_private": 1,
				"attached_to_doctype": CONVERSATION,
				"attached_to_name": conversation,
			}
		).insert(ignore_permissions=True)
		kept.append({"file_url": file.file_url, "file_name": file.file_name, "file": file.name, "type": kind})
	return kept
