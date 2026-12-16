"""Offline unit tests for lighter_client (no network, no SDK signer)."""

import io
import json
import sys
import unittest
from types import SimpleNamespace
from unittest import mock

import lighter_client
from lighter_client import (
    LighterClient,
    LighterError,
    scale_price,
    scale_size,
    unscale_price,
    unscale_size,
)

MARKET_JSON = {
    "code": 200,
    "order_book_details": [
        {
            "symbol": "ETH",
            "market_id": 0,
            "status": "active",
            "size_decimals": 4,
            "price_decimals": 2,
            "min_base_amount": "0.001",
            "min_quote_amount": "10.000000",
            "mark_price": "3000.00",
            "index_price": "3001.00",
        },
        {
            "symbol": "BTC",
            "market_id": 1,
            "status": "active",
            "size_decimals": 5,
            "price_decimals": 1,
            "min_base_amount": "0.00007",
            "min_quote_amount": "10.000000",
            "mark_price": "100000.0",
            "index_price": "100010.5",
        },
    ],
    "spot_order_book_details": [],
}


def fake_urlopen(payload):
    def _open(url, timeout=None):
        return io.BytesIO(json.dumps(payload).encode())

    return _open


class FakeSigner:
    """Records calls; returns SDK-shaped (tx, response, error) tuples."""

    def __init__(self, error=None):
        self.calls = []
        self.error = error
        self.auth_calls = 0

    def _result(self, name, args):
        self.calls.append((name, args))
        if self.error:
            return (None, None, self.error)
        return (object(), SimpleNamespace(code=200, message="", tx_hash="0xabc"), None)

    async def create_market_order(self, *args):
        return self._result("create_market_order", args)

    async def create_sl_order(self, *args):
        return self._result("create_sl_order", args)

    async def modify_order(self, *args):
        return self._result("modify_order", args)

    async def cancel_order(self, *args):
        return self._result("cancel_order", args)

    async def update_leverage(self, *args):
        return self._result("update_leverage", args)

    def create_auth_token_with_expiry(self):
        self.auth_calls += 1
        return ("fake-token", None)


def make_client(signer=None, **kwargs):
    client = LighterClient(account_index=42, signer=signer or FakeSigner(), **kwargs)
    # Pre-seed the market cache so write-path tests need no HTTP at all.
    client._market_cache = {
        "symbol": "BTC",
        "market_index": 1,
        "size_decimals": 5,
        "price_decimals": 1,
        "min_base_amount": 0.00007,
        "min_quote_amount": 10.0,
        "mark_price": 100000.0,
        "index_price": 100010.5,
        "status": "active",
    }
    return client


class ScalingTests(unittest.TestCase):
    def test_scale_size_floors_to_tick(self):
        self.assertEqual(scale_size(0.123456789, 5), 12345)
        self.assertEqual(scale_size(0.00007, 5), 7)
        self.assertEqual(scale_size(1.0, 5), 100000)
        self.assertEqual(scale_size(0.000001, 5), 0)

    def test_scale_price_directions(self):
        self.assertEqual(scale_price(100000.04, 1, "down"), 1000000)
        self.assertEqual(scale_price(100000.04, 1, "up"), 1000001)
        self.assertEqual(scale_price(100000.04, 1, "nearest"), 1000000)
        self.assertEqual(scale_price(100000.05, 1, "nearest"), 1000001)
        self.assertEqual(scale_price(100000.0, 1, "up"), 1000000)
        self.assertEqual(scale_price(100000.0, 1, "down"), 1000000)

    def test_scale_price_bad_direction(self):
        with self.assertRaises(LighterError):
            scale_price(100.0, 1, "sideways")

    def test_unscale_round_trip(self):
        self.assertEqual(unscale_size(12345, 5), 0.12345)
        self.assertEqual(unscale_price(1000001, 1), 100000.1)


class MarketParsingTests(unittest.TestCase):
    def test_market_parsed_and_cached(self):
        client = LighterClient()
        with mock.patch.object(
            LighterClient, "_opener",
            return_value=SimpleNamespace(open=mock.Mock(side_effect=fake_urlopen(MARKET_JSON))),
        ) as patched_opener:
            patched = patched_opener.return_value.open
            market = client.market()
            client.market()  # second call served from cache
        self.assertEqual(patched.call_count, 1)
        self.assertEqual(
            market,
            {
                "symbol": "BTC",
                "market_index": 1,
                "size_decimals": 5,
                "price_decimals": 1,
                "min_base_amount": 0.00007,
                "min_quote_amount": 10.0,
                "mark_price": 100000.0,
                "index_price": 100010.5,
                "status": "active",
            },
        )

    def test_mark_price_is_fresh(self):
        client = LighterClient()
        payloads = [MARKET_JSON, json.loads(json.dumps(MARKET_JSON))]
        payloads[1]["order_book_details"][1]["mark_price"] = "101000.0"
        opens = iter(fake_urlopen(p) for p in payloads)
        with mock.patch.object(
            LighterClient, "_opener",
            return_value=SimpleNamespace(
                open=lambda url, timeout=None: next(opens)(url)),
        ):
            self.assertEqual(client.market()["mark_price"], 100000.0)
            self.assertEqual(client.mark_price(), 101000.0)

    def test_market_not_found(self):
        client = LighterClient(symbol="DOGE")
        with mock.patch.object(
            LighterClient, "_opener",
            return_value=SimpleNamespace(open=fake_urlopen(MARKET_JSON)),
        ):
            with self.assertRaises(LighterError):
                client.market()

    def test_market_not_active(self):
        payload = json.loads(json.dumps(MARKET_JSON))
        payload["order_book_details"][1]["status"] = "inactive"
        client = LighterClient()
        with mock.patch.object(
            LighterClient, "_opener",
            return_value=SimpleNamespace(open=fake_urlopen(payload)),
        ):
            with self.assertRaises(LighterError):
                client.market()


class OrderPlacementTests(unittest.TestCase):
    def test_place_stop_long_bound_math(self):
        signer = FakeSigner()
        client = make_client(signer)
        result = client.place_stop(position_long=True, size=0.01, trigger_price=99000.0)
        name, args = signer.calls[-1]
        self.assertEqual(name, "create_sl_order")
        market_index, coi, base_amount, trigger, price, is_ask, reduce_only = args
        self.assertEqual(market_index, 1)
        self.assertEqual(base_amount, 1000)
        self.assertEqual(trigger, 990000)
        # Bound 0.5% below trigger: 99000 * 0.995 = 98505.0 exactly.
        self.assertEqual(price, 985050)
        self.assertTrue(is_ask)
        self.assertTrue(reduce_only)
        self.assertEqual(result, {"client_order_index": coi, "tx_hash": "0xabc"})
        self.assertLess(coi, 1 << 48)

    def test_place_stop_short_bound_rounds_down(self):
        signer = FakeSigner()
        client = make_client(signer)
        # 101000.03 * 1.005 = 101505.03015 -> floor to tick 101505.0
        client.place_stop(position_long=False, size=0.02, trigger_price=101000.03)
        _, args = signer.calls[-1]
        _, _, base_amount, trigger, price, is_ask, reduce_only = args
        self.assertEqual(base_amount, 2000)
        self.assertEqual(trigger, 1010000)  # nearest tick
        self.assertEqual(price, 1015050)
        self.assertFalse(is_ask)
        self.assertTrue(reduce_only)

    def test_place_stop_long_bound_rounds_up(self):
        signer = FakeSigner()
        client = make_client(signer)
        # 99000.03 * 0.995 = 98505.02985 -> ceiling to tick 98505.1,
        # so slippage never exceeds the intended 0.5%.
        client.place_stop(position_long=True, size=0.01, trigger_price=99000.03)
        _, args = signer.calls[-1]
        self.assertEqual(args[4], 985051)

    def test_modify_stop_uses_same_bound(self):
        signer = FakeSigner()
        client = make_client(signer)
        result = client.modify_stop(
            order_index=777, size=0.01, trigger_price=99500.0, position_long=True
        )
        name, args = signer.calls[-1]
        self.assertEqual(name, "modify_order")
        # (market_index, order_index, base_amount, price, trigger_price)
        self.assertEqual(args, (1, 777, 1000, 990025, 995000))
        self.assertEqual(result, {"tx_hash": "0xabc"})

    def test_market_order_buy_and_sell(self):
        signer = FakeSigner()
        client = make_client(signer)
        result = client.market_order(is_buy=True, size=0.005, worst_price=100500.09)
        name, args = signer.calls[-1]
        self.assertEqual(name, "create_market_order")
        # Buy bound floors to tick so it never exceeds worst_price; is_ask False.
        self.assertEqual(args[1:], (result["client_order_index"], 500, 1005000, False, False))

        client.market_order(is_buy=False, size=0.005, worst_price=99500.01, reduce_only=True)
        _, args = signer.calls[-1]
        # Sell bound ceilings to tick; is_ask True.
        self.assertEqual(args[2:], (500, 995001, True, True))

    def test_client_order_index_unique_and_bounded(self):
        client = make_client()
        indexes = [client._next_client_order_index() for _ in range(1000)]
        self.assertEqual(len(set(indexes)), 1000)
        self.assertTrue(all(0 < i < 1 << 48 for i in indexes))

    def test_set_leverage_and_cancel(self):
        signer = FakeSigner()
        client = make_client(signer)
        client.set_leverage(10, isolated=True)
        self.assertEqual(signer.calls[-1], ("update_leverage", (1, 1, 10)))
        client.set_leverage(5, isolated=False)
        self.assertEqual(signer.calls[-1], ("update_leverage", (1, 0, 5)))
        self.assertEqual(client.cancel_order(123), {"tx_hash": "0xabc"})
        self.assertEqual(signer.calls[-1], ("cancel_order", (1, 123)))

    def test_error_tuple_raises_lighter_error(self):
        client = make_client(FakeSigner(error="insufficient margin"))
        with self.assertRaises(LighterError) as ctx:
            client.market_order(is_buy=True, size=0.01, worst_price=100500.0)
        self.assertIn("insufficient margin", str(ctx.exception))
        with self.assertRaises(LighterError):
            client.set_leverage(10)
        with self.assertRaises(LighterError):
            client.place_stop(position_long=True, size=0.01, trigger_price=99000.0)

    def test_private_key_scrubbed_from_errors(self):
        client = make_client(FakeSigner(error="bad key SECRETKEY123 rejected"))
        client._api_private_key = "SECRETKEY123"
        with self.assertRaises(LighterError) as ctx:
            client.cancel_order(1)
        self.assertNotIn("SECRETKEY123", str(ctx.exception))

    def test_tiny_size_rejected(self):
        client = make_client()
        with self.assertRaises(LighterError):
            client.market_order(is_buy=True, size=0.000001, worst_price=100500.0)


class AccountParsingTests(unittest.TestCase):
    def _account_api(self, positions):
        detailed = SimpleNamespace(
            available_balance="1234.56",
            collateral="2000.00",
            positions=positions,
        )
        return SimpleNamespace(
            # Mirrors the real SDK: AccountApi.account(by, value) takes no auth.
            account=lambda by, value: SimpleNamespace(accounts=[detailed])
        )

    def _position(self, **overrides):
        fields = dict(
            market_id=1,
            sign=-1,
            position="0.01500",
            avg_entry_price="100000.0",
            allocated_margin="150.0",
            unrealized_pnl="-12.5",
            margin_mode=1,
            initial_margin_fraction="1000",
        )
        fields.update(overrides)
        return SimpleNamespace(**fields)

    def test_account_and_position_parsing(self):
        client = make_client(
            account_api=self._account_api(
                [self._position(market_id=0, sign=1), self._position()]
            )
        )
        self.assertEqual(client.account(), {"free_usdc": 1234.56, "collateral": 2000.0})
        self.assertEqual(
            client.position(),
            {
                "long": False,
                "size": 0.015,
                "entry_price": 100000.0,
                "margin": 150.0,
                "unrealized_pnl": -12.5,
                "margin_mode": 1,
                "initial_margin_fraction": 1000,
            },
        )

    def test_position_flat_or_absent_is_none(self):
        client = make_client(account_api=self._account_api([self._position(position="0")]))
        self.assertIsNone(client.position())
        client = make_client(account_api=self._account_api([]))
        self.assertIsNone(client.position())

    def test_open_orders_parsing(self):
        order = SimpleNamespace(
            order_index=555,
            client_order_index=999,
            type="stop-loss",
            is_ask=True,
            reduce_only=True,
            trigger_price="99000.0",
            price="98505.0",
            remaining_base_amount="0.01000",
            status="open",
        )
        order_api = SimpleNamespace(
            account_active_orders=lambda authorization, account_index, market_id: (
                SimpleNamespace(orders=[order])
            )
        )
        client = make_client(order_api=order_api)
        self.assertEqual(
            client.open_orders(),
            [
                {
                    "order_index": 555,
                    "client_order_index": 999,
                    "type": "stop-loss",
                    "is_ask": True,
                    "reduce_only": True,
                    "trigger_price": 99000.0,
                    "price": 98505.0,
                    "remaining_base_amount": 0.01,
                    "status": "open",
                }
            ],
        )

    def test_auth_token_cached(self):
        signer = FakeSigner()
        order_api = SimpleNamespace(
            account_active_orders=lambda authorization, account_index, market_id: (
                SimpleNamespace(orders=[])
            )
        )
        client = make_client(signer, order_api=order_api)
        client.open_orders()
        client.open_orders()
        self.assertEqual(signer.auth_calls, 1)

    def test_account_read_needs_no_auth_token(self):
        signer = FakeSigner()
        client = make_client(signer, account_api=self._account_api([]))
        client.account()
        self.assertEqual(signer.auth_calls, 0)

    def test_missing_credentials_raise(self):
        client = LighterClient()
        client._market_cache = make_client()._market_cache
        with self.assertRaises(LighterError):
            client.set_leverage(10)
        with self.assertRaises(LighterError):
            client.account()


class AsyncSdkApiTests(unittest.TestCase):
    """The real SDK's AccountApi/OrderApi methods are coroutines."""

    def test_async_account_and_orders_are_awaited_on_the_client_loop(self):
        detailed = SimpleNamespace(available_balance="80.5", collateral="90", positions=[])
        seen = {}

        class AsyncAccountApi:
            async def account(self, by, value):
                seen["account"] = (by, value)
                return SimpleNamespace(accounts=[detailed])

        class AsyncOrderApi:
            async def account_active_orders(self, authorization, account_index, market_id):
                seen["orders"] = (authorization, account_index, market_id)
                return SimpleNamespace(orders=[])

        client = make_client(account_api=AsyncAccountApi(), order_api=AsyncOrderApi())
        try:
            self.assertEqual(client.account_and_position()["free_usdc"], 80.5)
            self.assertEqual(client.open_orders(), [])
        finally:
            client.close()
        self.assertEqual(seen["account"], ("index", "42"))
        self.assertEqual(seen["orders"], ("fake-token", 42, 1))

    def test_close_is_idempotent_without_loop(self):
        client = make_client()
        client.close()
        client.close()


class CredentialValidationTests(unittest.TestCase):
    def test_api_key_index_out_of_range_is_rejected(self):
        for bad in (255, 123456, -1):
            with self.assertRaisesRegex(LighterError, "api_key_index"):
                LighterClient(account_index=1, api_key_index=bad, api_private_key="x")

    def test_valid_indices_are_accepted(self):
        LighterClient(account_index=123456, api_key_index=4, api_private_key="x")


import importlib.util

_HAS_SDK = importlib.util.find_spec("lighter") is not None


@unittest.skipUnless(_HAS_SDK, "lighter-sdk not installed")
class RealSdkContractTests(unittest.TestCase):
    """Pin the SDK call shapes this client relies on (run where the SDK is installed)."""

    def setUp(self):
        import lighter

        self.sdk = lighter

    def params(self, func):
        import inspect

        return list(inspect.signature(func).parameters)

    def test_api_methods_are_coroutines_with_expected_parameters(self):
        import inspect

        account = self.sdk.AccountApi.account
        orders = self.sdk.OrderApi.account_active_orders
        self.assertTrue(inspect.iscoroutinefunction(account))
        self.assertTrue(inspect.iscoroutinefunction(orders))
        self.assertEqual(self.params(account)[1:3], ["by", "value"])
        self.assertNotIn("authorization", self.params(account))
        self.assertEqual(self.params(orders)[1:4], ["authorization", "account_index", "market_id"])

    def test_signer_order_methods_argument_order(self):
        S = self.sdk.SignerClient
        self.assertEqual(self.params(S.create_market_order)[1:7],
                         ["market_index", "client_order_index", "base_amount",
                          "avg_execution_price", "is_ask", "reduce_only"])
        self.assertEqual(self.params(S.create_sl_order)[1:8],
                         ["market_index", "client_order_index", "base_amount",
                          "trigger_price", "price", "is_ask", "reduce_only"])
        self.assertEqual(self.params(S.modify_order)[1:6],
                         ["market_index", "order_index", "base_amount", "price", "trigger_price"])
        self.assertEqual(self.params(S.cancel_order)[1:3], ["market_index", "order_index"])
        self.assertEqual(self.params(S.update_leverage)[1:4],
                         ["market_index", "margin_mode", "leverage"])
        self.assertIn("api_key_index", self.params(S.create_auth_token_with_expiry))
        self.assertEqual(S.ISOLATED_MARGIN_MODE, lighter_client.ISOLATED_MARGIN_MODE)

    def test_api_client_is_built_on_the_client_loop(self):
        client = LighterClient(account_index=1)
        try:
            api_client = client._api_client()   # raised "no running event loop" before
            self.assertIs(client._api_client(), api_client)
            self.assertIsNotNone(client._account_api())
            self.assertIsNotNone(client._order_api())
        finally:
            client.close()


class ImportTests(unittest.TestCase):
    def test_module_import_does_not_import_sdk(self):
        # lighter_client was imported at the top of this file; if it imported
        # the SDK eagerly, 'lighter' would already be in sys.modules in a
        # fresh interpreter. (Other test modules may import it, so only
        # assert the module itself holds no SDK reference.)
        self.assertFalse(hasattr(lighter_client, "lighter"))
        self.assertNotIn("lighter", vars(lighter_client))


if __name__ == "__main__":
    unittest.main()
