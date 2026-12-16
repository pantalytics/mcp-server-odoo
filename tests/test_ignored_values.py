"""Create and write refuse values Odoo would drop without saying so (#180)."""

from unittest.mock import MagicMock

import pytest

from mcp_server_odoo.error_handling import ValidationError
from mcp_server_odoo.tools import OdooToolHandler
from mcp_server_odoo.tools.field_hints import ignored_values_error

FIELDS = {
    "id": {"type": "integer", "readonly": True, "store": True},
    "name": {"type": "char", "readonly": False, "store": True},
    "email": {"type": "char", "readonly": False, "store": True},
    # computed, not stored, no inverse: Odoo drops a value for it
    "display_name": {"type": "char", "readonly": True, "store": False},
    # computed with an inverse: writable though not stored
    "password": {"type": "char", "readonly": False, "store": False},
    # readonly in the view but stored: the ORM writes it
    "state": {"type": "selection", "readonly": True, "store": True},
    "country_id": {"type": "many2one", "relation": "res.country", "readonly": False, "store": True},
    "category_id": {
        "type": "many2many",
        "relation": "res.partner.category",
        "readonly": False,
        "store": True,
    },
}


@pytest.fixture
def connection():
    conn = MagicMock()
    conn.is_authenticated = True
    conn._base_url = "http://localhost:8069"
    conn.fields_get.return_value = FIELDS
    conn.read.return_value = [{"id": 7, "name": "X", "display_name": "X"}]
    conn.create.return_value = 7
    conn.create_bulk.return_value = [7, 8]
    return conn


@pytest.fixture
def handler(connection):
    app = MagicMock()
    app.tool = MagicMock(return_value=lambda f: f)
    return OdooToolHandler(app=app, connection=connection, access_controller=MagicMock())


class TestIgnoredValuesError:
    def test_writable_fields_pass(self, connection):
        assert (
            ignored_values_error(connection, "res.partner", ["name", "password", "state"]) is None
        )

    def test_computed_readonly_field_is_refused(self, connection):
        error = ignored_values_error(connection, "res.partner", ["name", "display_name"])
        assert isinstance(error, ValidationError)
        assert "Field 'display_name' is computed and read-only on res.partner" in str(error)
        assert "would not be saved" in str(error)

    def test_unknown_field_is_refused_with_close_names(self, connection):
        error = ignored_values_error(connection, "res.partner", ["emial"])
        assert "Unknown field 'emial' on res.partner (did you mean email?)" in str(error)

    def test_unreadable_fields_get_passes(self, connection):
        connection.fields_get.side_effect = Exception("no access")
        assert ignored_values_error(connection, "res.partner", ["whatever"]) is None


class TestToolsRefuse:
    @pytest.mark.asyncio
    async def test_record_create(self, handler, connection):
        with pytest.raises(ValidationError, match="display_name"):
            await handler._handle_create_record_tool(
                "res.partner", {"name": "X", "display_name": "Y"}
            )
        connection.create.assert_not_called()

    @pytest.mark.asyncio
    async def test_record_update(self, handler, connection):
        with pytest.raises(ValidationError, match="Unknown field 'nmae'"):
            await handler._handle_update_record_tool("res.partner", 7, {"nmae": "X"})
        connection.write.assert_not_called()

    @pytest.mark.asyncio
    async def test_records_create_checks_every_row(self, handler, connection):
        with pytest.raises(ValidationError, match="display_name"):
            await handler._handle_create_records_tool(
                "res.partner", [{"name": "A"}, {"name": "B", "display_name": "C"}]
            )
        connection.create_bulk.assert_not_called()

    @pytest.mark.asyncio
    async def test_records_update(self, handler, connection):
        with pytest.raises(ValidationError, match="display_name"):
            await handler._handle_update_records_tool("res.partner", [7], {"display_name": "X"})
        connection.write.assert_not_called()

    @pytest.mark.asyncio
    async def test_valid_values_still_write(self, handler, connection):
        result = await handler._handle_create_record_tool("res.partner", {"name": "X"})
        assert result["success"] is True
        connection.create.assert_called_once()


class TestLinkValues:
    """A link field given a name or [id, name] is emptied by Odoo with success."""

    def check(self, connection, vals):
        return ignored_values_error(connection, "res.partner", list(vals), [vals])

    def test_many2one_id_and_false_pass(self, connection):
        assert self.check(connection, {"country_id": 165}) is None
        assert self.check(connection, {"country_id": False}) is None

    def test_many2one_name_is_refused(self, connection):
        error = self.check(connection, {"country_id": "Netherlands"})
        assert isinstance(error, ValidationError)
        assert "Field 'country_id' is a link to res.country" in str(error)
        assert "record_search on res.country" in str(error)
        assert "Nothing was written" in str(error)

    def test_many2one_pair_is_refused_with_the_id(self, connection):
        error = self.check(connection, {"country_id": [165, "Netherlands"]})
        assert "takes the record's id (165), not the [id, name] pair" in str(error)

    def test_many2one_true_is_refused(self, connection):
        assert self.check(connection, {"country_id": True}) is not None

    def test_many2many_ids_and_commands_pass(self, connection):
        assert self.check(connection, {"category_id": [1, 2]}) is None
        assert self.check(connection, {"category_id": [[6, 0, [1, 2]]]}) is None
        assert self.check(connection, {"category_id": [(4, 3)]}) is None

    def test_many2many_names_are_refused(self, connection):
        assert self.check(connection, {"category_id": ["VIP"]}) is not None
        assert self.check(connection, {"category_id": "VIP"}) is not None

    @pytest.mark.asyncio
    async def test_record_update_refuses_a_name(self, handler, connection):
        with pytest.raises(ValidationError, match="country_id"):
            await handler._handle_update_record_tool(
                "res.partner", 7, {"country_id": "Netherlands"}
            )
        connection.write.assert_not_called()

    @pytest.mark.asyncio
    async def test_records_create_refuses_a_pair(self, handler, connection):
        with pytest.raises(ValidationError, match=r"\(165\)"):
            await handler._handle_create_records_tool(
                "res.partner", [{"name": "A", "country_id": [165, "Netherlands"]}]
            )
        connection.create_bulk.assert_not_called()

    @pytest.mark.asyncio
    async def test_record_create_with_an_id_writes(self, handler, connection):
        result = await handler._handle_create_record_tool(
            "res.partner", {"name": "X", "country_id": 165}
        )
        assert result["success"] is True


@pytest.mark.asyncio
async def test_record_update_says_a_missing_record_is_missing(handler, connection):
    """Odoo answers read(ids=[999999], fields=['id']) with the id; the existence
    check asks for display_name, which comes back empty for a missing record."""
    connection.read.side_effect = lambda model, ids, fields=None: (
        [{"id": i} for i in ids] if fields == ["id"] else []
    )
    with pytest.raises(Exception, match="Record not found: res.partner with ID 999999"):
        await handler._handle_update_record_tool("res.partner", 999999, {"name": "X"})
    connection.write.assert_not_called()
