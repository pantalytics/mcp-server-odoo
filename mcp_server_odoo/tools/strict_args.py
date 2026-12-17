"""Refuse a tool argument the tool does not have, instead of dropping it.

The SDK's argument models ignore unknown keys. A model that wrote `id` for
`ids`, `group_by` for `groupby` or `filters` for `domain` got a success with
the target or the filter gone: a write that changed nothing, or every record
presented as the answer. The advertised schema stays as it is; only the
validation refuses, and names the argument it probably meant.
"""

from __future__ import annotations

import difflib
from typing import Any

from mcp.server.mcpserver.tools import Tool, ToolManager
from pydantic import model_validator
from pydantic_core import PydanticCustomError

# Words a model reaches for that a close spelling match would get wrong:
# `filters` is nearer to `fields` than to `domain`.
_MEANT = {
    "filter": "domain",
    "filters": "domain",
    "where": "domain",
    "search_domain": "domain",
    "group_by": "groupby",
    "values": "vals",
}


def _guess(key: str, known: list) -> str | None:
    meant = _MEANT.get(key)
    if meant in known:
        return meant
    close = difflib.get_close_matches(key, known, n=1, cutoff=0.6)
    return close[0] if close else None


def forbid_unknown_arguments(app: Any, tool_name: str) -> None:
    """Make the registered tool `tool_name` refuse arguments it does not declare.

    A tool without arguments is left alone: some clients send a placeholder
    (`random_string`) to a tool that takes nothing.
    """
    manager = getattr(app, "_tool_manager", None)
    if not isinstance(manager, ToolManager):
        return  # not an MCPServer (a test double): nothing to validate
    tool = manager.get_tool(tool_name)
    if not isinstance(tool, Tool):
        return
    base = tool.fn_metadata.arg_model
    known = sorted(f.alias or name for name, f in base.model_fields.items())
    if not known:
        return

    def _refuse_unknown(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        unknown = [key for key in data if key not in known]
        if not unknown:
            return data
        key = unknown[0]
        guess = _guess(key, known)
        hint = f" Did you mean '{guess}'?" if guess else f" It takes: {', '.join(known)}."
        raise PydanticCustomError(
            "unknown_argument",
            "Unknown argument '{key}' for {tool}.{hint} Nothing was done.",
            {"key": key, "tool": tool_name, "hint": hint},
        )

    strict = type(
        base.__name__,
        (base,),
        {
            "__module__": base.__module__,
            "_refuse_unknown": model_validator(mode="before")(classmethod(_refuse_unknown)),
        },
    )
    tool.fn_metadata.arg_model = strict
