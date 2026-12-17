# SPDX-License-Identifier: MPL-2.0
# SPDX-FileCopyrightText: 2025-2026 Pantalytics B.V.
"""Take a file from the client without its bytes passing through the model.

The upload half of MCP's files extension (``io.modelcontextprotocol/files``,
revision 2026-07-28), as Claude documents it at
https://claude.com/docs/connectors/building/files. A tool argument marked
``x-mcp-file`` arrives as a description of the file (id, name, type, size,
digest) and no bytes. The tool answers ``input_required`` with an upload
target per file and an opaque ``requestState``; the client PUTs the bytes to
the target, outside JSON-RPC, and calls the tool again with the same
arguments and the state. Only then does the tool run, with the bytes.

``UploadStore`` is that exchange's memory: the state (who asked, for which
call, which files, until when, used or not) and the bytes that arrived,
behind ``PUT /uploads/{token}``. Like the download store it lives in this
process, so one server process; a state dies with the process, and the
client then gets an error and can try again.

The rules are the client's: the state is opaque, tied to the user, the tool
and its arguments, used once and expired after about an hour; a file is
accepted only whole and at the size announced; the 2xx comes only once it is
stored, and a mismatch on the retry is an error result, never a run.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import time
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional

from starlette.requests import Request
from starlette.responses import Response
from starlette.routing import Route

from .downloads import FILES_EXTENSION, sha256_digest

UPLOAD_PATH = "/uploads/{token}"
"""Where the client sends a file's bytes, below the server's public address."""

UPLOAD_TTL_SECONDS = 3600
"""How long a request state and its targets live. The docs ask about an hour."""

MAX_UPLOAD_BYTES = 25 * 1024 * 1024
"""Largest file a tool takes; the same cap as binary_field_set and file_get."""

MAX_PENDING_BYTES = 256 * 1024 * 1024
"""All announced files waiting at once. Past it a new upload is refused."""

MAX_PENDING_PER_OWNER = 2 * 25 * 1024 * 1024
"""What one person may have announced and not yet used. Keeps one agent that
asks and never uploads from filling the server's room for everybody."""

FILE_ARGUMENT_SCHEMA: Dict[str, Any] = {
    "type": "object",
    "description": "A file the user gave you. Pass the file object the client gives you; "
    "never base64 or a path.",
    "x-mcp-file": {"maxSize": MAX_UPLOAD_BYTES},
    "properties": {
        "id": {"type": "string"},
        "name": {"type": "string"},
        "mimeType": {"type": "string"},
        "size": {"type": "integer", "minimum": 0},
        "digest": {
            "type": "object",
            "properties": {
                "algorithm": {"const": "sha-256"},
                "value": {"type": "string"},
            },
            "required": ["algorithm", "value"],
        },
    },
    "required": ["id", "mimeType", "size"],
}
"""The schema of a file argument, with the marker the client looks for."""


class UploadRefused(Exception):
    """The retry does not match what was asked for, or the bytes are wrong."""


@dataclass
class _Expected:
    token: str
    file_id: str
    size: int
    digest: Optional[str]
    data: Optional[bytes] = None


@dataclass
class _State:
    owner: str
    call: str
    files: List[_Expected]
    expires_at: float
    used: bool = False
    pending: int = field(init=False)

    def __post_init__(self) -> None:
        self.pending = sum(f.size for f in self.files)


def call_fingerprint(tool: str, arguments: Dict[str, Any]) -> str:
    """One string for a tool and its arguments, to tie a state to its call."""
    canonical = json.dumps([tool, arguments], sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode()).hexdigest()


def file_digest(file: Dict[str, Any]) -> Optional[str]:
    """The announced SHA-256 (base64url, no padding), when the client sent one."""
    digest = file.get("digest")
    if isinstance(digest, dict) and digest.get("algorithm") == "sha-256":
        value = digest.get("value")
        return value if isinstance(value, str) and value else None
    return None


class UploadStore:
    """Request states and the bytes sent for them, each behind an unguessable URL."""

    def __init__(
        self,
        public_url: str,
        *,
        ttl_seconds: int = UPLOAD_TTL_SECONDS,
        max_pending_bytes: int = MAX_PENDING_BYTES,
        max_pending_per_owner: int = MAX_PENDING_PER_OWNER,
        clock: Callable[[], float] = time.time,
    ):
        if not public_url or not public_url.startswith(("https://", "http://")):
            raise ValueError("public_url must be the server's http(s) address")
        self.public_url = public_url.rstrip("/")
        self.ttl_seconds = ttl_seconds
        self.max_pending_bytes = max_pending_bytes
        self.max_pending_per_owner = max_pending_per_owner
        self._clock = clock
        self._states: Dict[str, _State] = {}
        self._targets: Dict[str, _Expected] = {}

    def ask(self, owner: str, call: str, files: List[Dict[str, Any]]) -> tuple:
        """Open a state for ``files``. Returns (request_state, upload targets)."""
        self._expire()
        expected = [
            _Expected(
                token=secrets.token_urlsafe(32),
                file_id=str(f["id"]),
                size=int(f["size"]),
                digest=file_digest(f),
            )
            for f in files
        ]
        state = _State(owner, call, expected, self._clock() + self.ttl_seconds)
        # Asking again for the same call replaces the earlier ask: a retry
        # loop holds one reservation, not one per attempt.
        for state_id in [k for k, v in self._states.items() if (v.owner, v.call) == (owner, call)]:
            self._drop(state_id)
        mine = sum(s.pending for s in self._states.values() if s.owner == owner)
        if mine + state.pending > self.max_pending_per_owner:
            raise UploadRefused(
                "You have too many uploads waiting; finish or wait for them before a new one"
            )
        held = sum(s.pending for s in self._states.values() if not s.used)
        if held + state.pending > self.max_pending_bytes:
            raise UploadRefused("The server is taking in too many files right now; try again")
        state_id = secrets.token_urlsafe(32)
        self._states[state_id] = state
        for target in expected:
            self._targets[target.token] = target
        targets = [
            {
                "fileId": target.file_id,
                "url": f"{self.public_url}{UPLOAD_PATH.format(token=target.token)}",
                "headers": {"Content-Type": f.get("mimeType") or "application/octet-stream"},
                "credentials": "omit",
            }
            for target, f in zip(expected, files, strict=True)
        ]
        return state_id, targets

    def receive(self, token: str, data: bytes) -> Optional[str]:
        """Keep the bytes sent to ``token``. Returns None, or why they were refused."""
        self._expire()
        target = self._targets.get(token)
        if target is None:
            return "unknown"
        if target.data is not None:
            return "already received"
        if len(data) != target.size:
            return f"expected {target.size} bytes, got {len(data)}"
        target.data = data
        return None

    def take(self, state_id: str, owner: str, call: str) -> Dict[str, bytes]:
        """The files of a state, once, for the call and the person it was made for."""
        self._expire()
        state = self._states.get(state_id)
        if state is None:
            raise UploadRefused("This upload has expired or does not exist; call the tool again")
        if state.used:
            raise UploadRefused("This upload was already used")
        if state.owner != owner or state.call != call:
            raise UploadRefused("This upload belongs to another call")
        state.used = True
        files: Dict[str, bytes] = {}
        try:
            for target in state.files:
                if target.data is None:
                    raise UploadRefused(f"File {target.file_id} did not arrive")
                if target.digest and sha256_digest(target.data) != target.digest:
                    raise UploadRefused(f"File {target.file_id} does not match its digest")
                files[target.file_id] = target.data
        finally:
            self._drop(state_id)
        return files

    def _expire(self) -> None:
        now = self._clock()
        for state_id in [s for s, st in self._states.items() if st.expires_at <= now]:
            self._drop(state_id)

    def _drop(self, state_id: str) -> None:
        state = self._states.pop(state_id, None)
        if state is not None:
            for target in state.files:
                self._targets.pop(target.token, None)


def upload_route(store: UploadStore) -> Route:
    """``PUT /uploads/{token}``: the bytes of one announced file, whole, once."""

    async def receive(request: Request) -> Response:
        target = store._targets.get(request.path_params["token"])
        if target is None:
            return Response("This upload link has expired or does not exist.", 404)
        body = bytearray()
        async for chunk in request.stream():
            body.extend(chunk)
            if len(body) > target.size:
                return Response(f"More than the {target.size} bytes announced.", 413)
        refused = store.receive(request.path_params["token"], bytes(body))
        if refused:
            return Response(f"Upload refused: {refused}.", 409 if "already" in refused else 400)
        return Response(status_code=204)

    from .downloads import redact_download_tokens

    redact_download_tokens("uvicorn.access")
    return Route(UPLOAD_PATH, receive, methods=["PUT"], name="upload")


def client_accepts_uploads(ctx: Any) -> bool:
    """Whether this call's client declared the files extension's ``upload``."""
    if ctx is None:
        return False
    try:
        capabilities = ctx.client_capabilities
    except Exception:
        return False
    extensions = getattr(capabilities, "extensions", None) if capabilities else None
    settings = extensions.get(FILES_EXTENSION) if isinstance(extensions, dict) else None
    return isinstance(settings, dict) and "upload" in settings


def upload_meta(targets: List[Dict[str, Any]]) -> Dict[str, Any]:
    """The ``_meta`` of an upload request."""
    return {FILES_EXTENSION: {"uploads": targets}}
