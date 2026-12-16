"""payment_register refuses an amount above what is open, unless asked for.

Live on Odoo 19 an amount of 1,000,000 on an invoice with 19,681.25 open
registered a payment of 1,000,000, and the answer said only "Left to pay: 0.0",
which reads as a clean full payment.

The check asks the wizard (``payment_difference``, in the payment's currency),
the way Odoo's own form does: comparing the amount with the invoices'
``amount_residual`` refused 200 EUR paid on 100 USD open at a rate of 2.
"""

from unittest.mock import Mock

import pytest

from mcp_server_odoo.error_handling import ValidationError
from mcp_server_odoo.tools import OdooToolHandler

PAYMENT_ACTION = {
    "type": "ir.actions.act_window",
    "res_model": "account.payment.register",
    "context": {},
}
NAMES = [{"id": 31, "display_name": "INV/2026/00003"}]
PAID = [{"id": 31, "name": "INV/2026/00003", "amount_residual": 0.0}]


def _wizard(difference, currency="EUR"):
    return [{"id": 77, "payment_difference": difference, "currency_id": [1, currency]}]


@pytest.fixture
def connection():
    conn = Mock()
    conn.is_authenticated = True
    conn._base_url = "http://localhost:8069"
    conn.create.return_value = 77
    return conn


@pytest.fixture
def handler(connection):
    app = Mock()
    app.tool = Mock(side_effect=lambda **kwargs: lambda func: func)
    config = Mock()
    config.url = "http://localhost:8069"
    return OdooToolHandler(app, connection, Mock(), config)


async def _pay(handler, decision, ids=(31,)):
    return await handler._handle_execute_method_tool(
        "account.move", "action_register_payment", ids=list(ids), decision=decision
    )


def _completed(connection):
    return [
        c
        for c in connection.call_method.call_args_list
        if c.args[:2] == ("account.payment.register", "action_create_payments")
    ]


@pytest.mark.asyncio
async def test_more_than_open_is_refused_and_nothing_is_paid(handler, connection):
    connection.call_method.side_effect = [PAYMENT_ACTION, True]
    connection.read.side_effect = [_wizard(19681.25 - 1000000), NAMES]

    with pytest.raises(ValidationError) as exc:
        await _pay(handler, {"amount": 1000000})

    assert str(exc.value) == (
        "INV/2026/00003 has 19,681.25 EUR open; the amount is 1,000,000.00 EUR. "
        "Nothing was paid. To keep the difference as credit, add overpay: true."
    )
    assert _completed(connection) == []


@pytest.mark.asyncio
async def test_the_wizard_is_asked_in_the_payments_currency(handler, connection):
    """200 EUR on 100 USD open at rate 2 is exactly what is open: Odoo's
    wizard says payment_difference 0, so it pays and says nothing about credit."""
    connection.call_method.side_effect = [PAYMENT_ACTION, True]
    connection.read.side_effect = [_wizard(0.0), PAID]

    result = await _pay(handler, {"amount": 200.0, "journal_id": 9})

    assert "more than was open" not in result["message"]
    assert "Payment of 200.00 EUR registered." in result["message"]
    assert len(_completed(connection)) == 1
    wizard_read = connection.read.call_args_list[0]
    assert wizard_read.args[0] == "account.payment.register"
    assert wizard_read.args[1] == [77]
    assert "payment_difference" in wizard_read.args[2]


@pytest.mark.asyncio
async def test_overpay_true_pays_and_says_the_difference(handler, connection):
    connection.call_method.side_effect = [PAYMENT_ACTION, True]
    connection.read.side_effect = [_wizard(-318.75), PAID]

    result = await _pay(handler, {"amount": 20000, "overpay": True})

    assert "Payment of 20,000.00 EUR registered." in result["message"]
    assert "That is 318.75 EUR more than was open; it stays as credit." in result["message"]
    _, vals = connection.create.call_args.args[:2]
    assert "overpay" not in vals and vals["amount"] == 20000
    assert len(_completed(connection)) == 1


@pytest.mark.asyncio
async def test_the_open_amount_exactly_passes(handler, connection):
    connection.call_method.side_effect = [PAYMENT_ACTION, True]
    connection.read.side_effect = [_wizard(0.0), PAID]

    result = await _pay(handler, {"amount": 19681.25})

    assert "more than was open" not in result["message"]
    assert len(_completed(connection)) == 1


@pytest.mark.asyncio
async def test_two_invoices_refused_names_both(handler, connection):
    connection.call_method.side_effect = [PAYMENT_ACTION, True]
    connection.read.side_effect = [
        _wizard(-1.0, "USD"),
        [{"id": 31, "display_name": "A"}, {"id": 32, "display_name": "B"}],
    ]

    with pytest.raises(ValidationError, match=r"^A, B have 30.00 USD open; the amount is 31.00"):
        await _pay(handler, {"amount": 31.0}, ids=(31, 32))
    assert _completed(connection) == []


@pytest.mark.asyncio
async def test_no_amount_takes_odoos_default_without_asking(handler, connection):
    connection.call_method.side_effect = [PAYMENT_ACTION, True]
    connection.read.side_effect = [PAID]

    result = await _pay(handler, {})

    assert "Payment registered." in result["message"]
    assert len(_completed(connection)) == 1
