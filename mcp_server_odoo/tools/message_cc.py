"""Whether this Odoo takes a cc address on message_post.

``outgoing_email_to`` exists on mail.message from Odoo 19. Odoo 17 and 18
refuse it with a ValueError, but 14 to 16 put an unknown keyword aside and
post without it: the message went out, the cc did not, and the answer said
success. So the field is asked for first, and a cc is refused before
anything is posted on an Odoo that cannot send it.
"""

from __future__ import annotations

from ..connection_protocol import OdooConnectionProtocol
from ..error_handling import ValidationError
from ._common import run_blocking

CC_FIELD = "outgoing_email_to"


async def refuse_cc_without_support(connection: OdooConnectionProtocol) -> None:
    """Raise a one-sentence refusal when mail.message has no cc field."""
    fields = await run_blocking(connection, connection.fields_get, "mail.message", ["type"])
    if CC_FIELD not in (fields or {}):
        raise ValidationError(
            "This Odoo cannot send a message to a cc address (Odoo 19 and later can). "
            "Nothing was posted. Make the address a contact and pass its id in "
            "partner_ids instead."
        )
