"""payment_register refuses an amount above what is open, unless asked for.

Live on Odoo 19 an amount of 1,000,000 on an invoice with 19,681.25 open
registered a payment of 1,000,000, and the answer said only "Left to pay: 0.0",
which reads as a clean full payment.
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
OPEN = [
    {"id": 31, "name": "INV/2026/00003", "amount_residual": 19681.25, "currency_id": [1, "EUR"]}
]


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


async def _pay(handler, decision):
    return await handler._handle_execute_method_tool(
        "account.move", "action_register_payment", ids=[31], decision=decision
    )


@pytest.mark.asyncio
async def test_more_than_open_is_refused_and_nothing_is_paid(handler, connection):
    connection.call_method.side_effect = [PAYMENT_ACTION, True]
    connection.read.return_value = OPEN

    with pytest.raises(ValidationError) as exc:
        await _pay(handler, {"amount": 1000000})

    assert str(exc.value) == (
        "INV/2026/00003 has 19,681.25 open; the amount is 1,000,000.00. Nothing was paid. "
        "To keep the difference as credit, add overpay: true."
    )
    connection.create.assert_not_called()


@pytest.mark.asyncio
async def test_overpay_true_pays_and_says_the_difference(handler, connection):
    connection.call_method.side_effect = [PAYMENT_ACTION, True]
    connection.read.side_effect = [
        OPEN,
        [{"id": 31, "name": "INV/2026/00003", "amount_residual": 0.0}],
    ]

    result = await _pay(handler, {"amount": 20000, "overpay": True})

    assert "Payment of 20,000.00 registered." in result["message"]
    assert "That is 318.75 more than was open; it stays as credit." in result["message"]
    _, vals = connection.create.call_args.args[:2]
    assert "overpay" not in vals and vals["amount"] == 20000


@pytest.mark.asyncio
async def test_the_open_amount_exactly_passes(handler, connection):
    connection.call_method.side_effect = [PAYMENT_ACTION, True]
    connection.read.side_effect = [
        OPEN,
        [{"id": 31, "name": "INV/2026/00003", "amount_residual": 0.0}],
    ]

    result = await _pay(handler, {"amount": 19681.25})

    assert "more than was open" not in result["message"]
    connection.create.assert_called_once()


@pytest.mark.asyncio
async def test_invoices_in_two_currencies_are_not_added_up(handler, connection):
    connection.call_method.side_effect = [PAYMENT_ACTION, True]
    connection.read.side_effect = [
        [
            {"id": 31, "name": "A", "amount_residual": 10.0, "currency_id": [1, "EUR"]},
            {"id": 32, "name": "B", "amount_residual": 10.0, "currency_id": [2, "USD"]},
        ],
        [],
    ]

    await handler._handle_execute_method_tool(
        "account.move", "action_register_payment", ids=[31, 32], decision={"amount": 25.0}
    )

    connection.create.assert_called_once()
