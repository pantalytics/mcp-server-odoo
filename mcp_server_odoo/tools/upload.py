# SPDX-License-Identifier: MPL-2.0
# SPDX-FileCopyrightText: 2025-2026 Pantalytics B.V.
"""``file_upload``: a file the user gave the chat, into Odoo, past the model.

The upload half of issue #238 (and #155). ``binary_field_set`` needs a public
URL, and ``record_create`` on ir.attachment with ``datas`` makes the model
type base64, which breaks past a few kilobytes. Here the file argument is
marked ``x-mcp-file`` (uploads.py), so the client describes the file and
sends its bytes to this server itself:

1. First call: the file's description, no bytes. Everything that can refuse
   the call (access, record, field) is checked now, so nobody uploads for a
   call that cannot run. The answer is ``input_required`` with an upload
   target.
2. The client PUTs the bytes to ``/uploads/<token>``.
3. Second call: the same arguments and the state. The bytes are checked
   against the announced size and digest, then written: as an ir.attachment
   on the record, or into the binary field named.

A client that does not declare upload is told to use binary_field_set with a
URL; there is no path where the model carries the bytes.
"""

from __future__ import annotations

import base64
from typing import Annotated, Any, Dict, Optional, Union

from mcp.server.mcpserver import Context
from mcp.types import CallToolResult, InputRequiredResult, TextContent, ToolAnnotations
from pydantic import WithJsonSchema

from ..access_control import AccessControlError
from ..error_handling import ValidationError
from ..error_sanitizer import ErrorSanitizer
from ..odoo_connection import OdooConnectionError
from ..uploads import (
    FILE_ARGUMENT_SCHEMA,
    MAX_UPLOAD_BYTES,
    UploadRefused,
    UploadStore,
    call_fingerprint,
    client_accepts_uploads,
    upload_meta,
)
from ._common import (
    _BINARY_UPLOAD_SEMAPHORE,
    _current_sub,
    logger,
    odoo_error_as_validation,
    run_blocking,
    validate_access,
)
from .files import _safe_name, attachment_content_field

FileArgument = Annotated[Dict[str, Any], WithJsonSchema(FILE_ARGUMENT_SCHEMA)]


class UploadToolsMixin:
    """``file_upload``. ``uploads`` is set by whoever serves the upload route."""

    uploads: Optional[UploadStore] = None

    def _register_upload_tools(self):
        """Register the file upload tool."""

        @self.tool(  # type: ignore[attr-defined]
            title="Attach File (upload a file the user gave you)",
            annotations=ToolAnnotations(
                read_only_hint=False,
                destructive_hint=True,  # with field_name it overwrites the field
                idempotent_hint=False,
                open_world_hint=True,
            ),
        )
        async def file_upload(
            model: str,
            record_id: int,
            file: FileArgument,
            field_name: Optional[str] = None,
            connection: Optional[str] = None,
            ctx: Optional[Context] = None,  # injected by the SDK, never by the model
        ) -> Union[CallToolResult, InputRequiredResult]:
            """Put a file the user gave you into Odoo: as an attachment on a record,
            or into a binary/image field.

            Use this for: a PDF, receipt, photo or spreadsheet the user dropped
            in the chat that belongs on a sale order, invoice, lead, contact,
            task. Pass the file object your client gives you for the upload;
            its bytes go to the server directly and never through you. Do NOT
            base64-encode a file or paste its content.

            Without `field_name` the file becomes an attachment on the record
            (it shows in the record's chatter and attachments). With
            `field_name` it is written into that Binary/Image field and
            replaces what was there (e.g. product.template image_1920).

            If your client cannot upload files, this tool says so: then ask
            the user for a public URL and use binary_field_set.

            Args:
                model: Odoo model of the record, e.g. 'sale.order'.
                record_id: ID of the record.
                file: The file to upload, as your client provides it.
                field_name: Optional. A Binary or Image field to write instead
                    of adding an attachment.
                connection: Optional. Target a specific Odoo connection by the
                    id from server_info_get's `connections` list. Hosted
                    multi-tenant only; ignored when self-hosting.

            Returns:
                The attachment's id (or the field written), the file's name and
                size, and the record's URL.
            """
            result = await self._handle_file_upload_tool(
                model, record_id, file, field_name, connection, ctx
            )
            if isinstance(result, CallToolResult):
                self._track_usage(_current_sub.get(), "file_upload")  # type: ignore[attr-defined]
            return result

    async def _handle_file_upload_tool(
        self,
        model: str,
        record_id: int,
        file: Dict[str, Any],
        field_name: Optional[str],
        connection_selector: Optional[str] = None,
        ctx: Any = None,
    ) -> Union[CallToolResult, InputRequiredResult]:
        """Ask for the bytes on the first call, write them on the second."""
        size = file.get("size") if isinstance(file, dict) else None
        if not isinstance(size, int) or not file.get("id"):
            raise ValidationError("`file` must be the file object your client gives you")
        if size <= 0:
            raise ValidationError("The file is empty")
        if size > MAX_UPLOAD_BYTES:
            raise ValidationError(
                f"The file is {size} bytes; the most this tool takes is {MAX_UPLOAD_BYTES} bytes"
            )
        state = getattr(ctx, "request_state", None) if ctx is not None else None
        try:
            connection, access_controller, sub = await self._get_user_context(  # type: ignore[attr-defined]
                connection_selector, writes=True
            )
            call = call_fingerprint(
                "file_upload",
                {
                    "model": model,
                    "record_id": record_id,
                    "file": file,
                    "field_name": field_name,
                    "connection": connection_selector,
                },
            )
            if state is None:
                if self.uploads is None or not client_accepts_uploads(ctx):
                    raise ValidationError(
                        "This client cannot upload a file to the server. Ask the user for a "
                        "public URL to the file and use binary_field_set, or to attach it in "
                        "Odoo itself."
                    )
                await self._check_target(
                    connection, access_controller, model, record_id, field_name
                )
                state_id, targets = self.uploads.ask(sub, call, [file])
                return InputRequiredResult(request_state=state_id, meta=upload_meta(targets))
            if self.uploads is None:
                raise ValidationError("This server takes no uploads")
            data = self.uploads.take(state, sub, call)[str(file["id"])]
            async with _BINARY_UPLOAD_SEMAPHORE:
                return await self._write_file(connection, model, record_id, field_name, file, data)
        except UploadRefused as e:
            return CallToolResult(content=[TextContent(type="text", text=str(e))], is_error=True)
        except ValidationError:
            raise
        except AccessControlError as e:
            raise ValidationError(f"AccessError: {e}") from e
        except OdooConnectionError as e:
            raise odoo_error_as_validation(e, writes=True) from e
        except Exception as e:
            logger.error(f"Error in file_upload tool: {e}")
            raise ValidationError(
                f"Failed to attach the file: {ErrorSanitizer.sanitize_message(str(e))}"
            ) from e

    async def _check_target(
        self,
        connection: Any,
        access_controller: Any,
        model: str,
        record_id: int,
        field_name: Optional[str],
    ) -> None:
        """Refuse before the upload what would be refused after it."""
        if field_name:
            await validate_access(connection, access_controller, model, "write")
        else:
            await validate_access(connection, access_controller, "ir.attachment", "create")
        # Not ["id"]: Odoo answers a read of only the id for a missing record too.
        if not await run_blocking(
            connection, connection.read, model, [record_id], ["display_name"]
        ):
            raise ValidationError(f"Record not found: {model} with ID {record_id}")
        if field_name:
            fields_info = await run_blocking(connection, connection.fields_get, model)
            info = fields_info.get(field_name) if isinstance(fields_info, dict) else None
            if info is None:
                raise ValidationError(f"Field '{field_name}' does not exist on model '{model}'")
            if info.get("type") not in ("binary", "image"):
                raise ValidationError(
                    f"Field '{field_name}' is type '{info.get('type')}', not binary/image"
                )
            if info.get("readonly"):
                raise ValidationError(f"Field '{field_name}' on '{model}' is readonly")

    async def _write_file(
        self,
        connection: Any,
        model: str,
        record_id: int,
        field_name: Optional[str],
        file: Dict[str, Any],
        data: bytes,
    ) -> CallToolResult:
        name = _safe_name(str(file.get("name") or f"file-{file['id']}"))
        b64 = base64.b64encode(data).decode("ascii")
        base_url = (
            getattr(connection, "_base_url", None)
            or (self.config.url if getattr(self, "config", None) else "")  # type: ignore[attr-defined]
        ).rstrip("/")
        record_url = f"{base_url}/web#id={record_id}&model={model}&view_type=form"
        if field_name:
            await run_blocking(connection, connection.write, model, [record_id], {field_name: b64})
            message = f"Wrote {name} ({len(data)} bytes) to {model}({record_id}).{field_name}."
            structured: Dict[str, Any] = {"field": field_name}
        else:
            content = await attachment_content_field(connection)
            vals = {"name": name, content: b64, "res_model": model, "res_id": record_id}
            if file.get("mimeType"):
                vals["mimetype"] = file["mimeType"]
            attachment_id = await run_blocking(connection, connection.create, "ir.attachment", vals)
            message = f"Attached {name} ({len(data)} bytes) to {model}({record_id})."
            structured = {"attachment_id": attachment_id}
        del b64
        structured.update(
            {
                "model": model,
                "record_id": record_id,
                "name": name,
                "size_bytes": len(data),
                "url": record_url,
                "message": message,
            }
        )
        return CallToolResult(
            content=[TextContent(type="text", text=message)], structured_content=structured
        )
