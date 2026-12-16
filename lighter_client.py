"""Synchronous client wrapper for the Lighter perp exchange (BTC by default).

Design notes
------------
* All public inputs/outputs are floats in human units (BTC, USDC). Scaling to
  the exchange's integer representation happens internally.
* The ``lighter`` SDK is imported lazily inside factory methods, so importing
  this module never requires the native signer library. Public market data is
  fetched with plain ``urllib`` and needs no credentials or SDK at all.
* Credentials are optional at construction time; authenticated operations
  raise :class:`LighterError` if they are missing. For testing, a fake signer
  and/or fake API objects can be injected via the ``signer`` / ``account_api``
  / ``order_api`` keyword arguments, or the ``_signer()`` / ``_account_api()``
  / ``_order_api()`` factory methods can be monkeypatched.
* The private key is never logged and is scrubbed out of any error message
  propagated from the SDK.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import threading
import time
import urllib.request
from decimal import ROUND_CEILING, ROUND_FLOOR, ROUND_HALF_UP, Decimal

__all__ = [
    "LighterError",
    "LighterClient",
    "scale_size",
    "scale_price",
    "unscale_size",
    "unscale_price",
]

DEFAULT_BASE_URL = "https://mainnet.zklighter.elliot.ai"

# Margin modes (mirror lighter.SignerClient constants; duplicated here so this
# module does not need to import the SDK).
CROSS_MARGIN_MODE = 0
ISOLATED_MARGIN_MODE = 1

# Auth tokens are created with the SDK default 10-minute expiry; refresh a
# little early so a token never expires mid-request.
_AUTH_TOKEN_TTL_SECONDS = 10 * 60
_AUTH_TOKEN_REFRESH_AFTER_SECONDS = 8 * 60

# Valid Lighter API key indices (0-3 are the web/mobile apps' keys; 255 is the
# SDK's "default key" sentinel, never a real index).
_MAX_API_KEY_INDEX = 254

# Stop-loss execution bound: allow execution up to 0.5% through the trigger.
_STOP_PRICE_BOUND_FRACTION = Decimal("0.005")


class LighterError(RuntimeError):
    """Any failure talking to Lighter (REST, SDK error tuple, bad input)."""


# --------------------------------------------------------------------------
# Scaling helpers (module level so they are directly unit-testable)
# --------------------------------------------------------------------------

def _to_decimal(value) -> Decimal:
    # str() round-trip avoids binary float noise, e.g. 0.1 -> Decimal("0.1").
    return Decimal(str(value))


def scale_size(size: float, size_decimals: int) -> int:
    """Scale a human size to the exchange integer, flooring to the size tick.

    Flooring guarantees we never order more than requested. Whether the
    result meets the market minimum is the caller's responsibility.
    """
    scaled = _to_decimal(size) * (Decimal(10) ** size_decimals)
    return int(scaled.to_integral_value(rounding=ROUND_FLOOR))


def scale_price(price: float, price_decimals: int, direction: str) -> int:
    """Scale a human price to the exchange integer with explicit rounding.

    ``direction`` is one of ``"down"`` (floor), ``"up"`` (ceiling) or
    ``"nearest"`` (half-up).
    """
    rounding = {
        "down": ROUND_FLOOR,
        "up": ROUND_CEILING,
        "nearest": ROUND_HALF_UP,
    }.get(direction)
    if rounding is None:
        raise LighterError(
            f"scale_price direction must be 'down', 'up' or 'nearest', got {direction!r}"
        )
    scaled = _to_decimal(price) * (Decimal(10) ** price_decimals)
    return int(scaled.to_integral_value(rounding=rounding))


def unscale_size(scaled: int, size_decimals: int) -> float:
    return float(Decimal(int(scaled)) / (Decimal(10) ** size_decimals))


def unscale_price(scaled: int, price_decimals: int) -> float:
    return float(Decimal(int(scaled)) / (Decimal(10) ** price_decimals))


def _stop_price_bound(trigger_price: float, position_long: bool, price_decimals: int) -> int:
    """Scaled worst-acceptable execution price for a stop-loss order.

    The bound sits 0.5% through the trigger (below it when closing a long,
    above it when closing a short) and is rounded to the tick in the safe
    direction: rounding never widens the slippage beyond the intended 0.5%
    (long stop bound rounds up, short stop bound rounds down).
    """
    trigger = _to_decimal(trigger_price)
    if position_long:
        bound = trigger * (Decimal(1) - _STOP_PRICE_BOUND_FRACTION)
        direction = "up"
    else:
        bound = trigger * (Decimal(1) + _STOP_PRICE_BOUND_FRACTION)
        direction = "down"
    return scale_price(bound, price_decimals, direction)


def _opt_float(value) -> float | None:
    if value is None or value == "":
        return None
    return float(value)


def _opt_int(value) -> int | None:
    if value is None or value == "":
        return None
    return int(float(value))


class LighterClient:
    """Sync wrapper around the Lighter REST API + signer SDK for one market."""

    def __init__(
        self,
        account_index=None,
        api_key_index=None,
        api_private_key=None,
        base_url: str = DEFAULT_BASE_URL,
        symbol: str = "BTC",
        *,
        signer=None,
        account_api=None,
        order_api=None,
    ):
        if api_key_index is not None and not 0 <= int(api_key_index) <= _MAX_API_KEY_INDEX:
            raise LighterError(
                f"api_key_index must be between 0 and {_MAX_API_KEY_INDEX}, got {api_key_index}"
                " (are the account-index and api-key-index files swapped?)"
            )
        if account_index is not None and int(account_index) < 0:
            raise LighterError(f"account_index must be >= 0, got {account_index}")
        self.account_index = account_index
        self.api_key_index = api_key_index
        self._api_private_key = api_private_key
        self.base_url = base_url.rstrip("/")
        self.symbol = symbol

        # Injectable collaborators (tests); lazily built from the SDK otherwise.
        self._injected_signer = signer
        self._injected_account_api = account_api
        self._injected_order_api = order_api
        self._signer_instance = None
        self._account_api_instance = None
        self._order_api_instance = None
        self._api_client_instance = None

        self._market_cache: dict | None = None
        self._auth_token: str | None = None
        self._auth_token_created_at: float = 0.0
        self._last_client_order_index = 0
        self._lock = threading.Lock()
        self._loop = None
        self._loop_thread = None

    # ------------------------------------------------------------------
    # Factories (lazy SDK import; monkeypatchable in tests)
    # ------------------------------------------------------------------

    def _has_credentials(self) -> bool:
        return (
            self.account_index is not None
            and self.api_key_index is not None
            and bool(self._api_private_key)
        )

    def _signer(self):
        if self._injected_signer is not None:
            return self._injected_signer
        if self._signer_instance is None:
            if not self._has_credentials():
                raise LighterError(
                    "Lighter credentials required for this operation "
                    "(account_index, api_key_index, api_private_key)"
                )
            import lighter  # lazy: native signer only needed when signing

            # One long-lived instance: the SDK keeps nonce state on it, and
            # SignerClient construction requires a running event loop (it
            # opens an aiohttp session), so build it on the client's loop.
            async def build():
                return lighter.SignerClient(
                    url=self.base_url,
                    account_index=self.account_index,
                    api_private_keys={self.api_key_index: self._api_private_key},
                )

            try:
                signer = self._run(build())
            except LighterError:
                raise
            except Exception as exc:
                raise LighterError(f"signer setup failed: {self._scrub(exc)}") from exc
            # Fail fast with a clear message when the key does not belong to
            # this account/index (instead of opaque errors on the first order).
            error = signer.check_client() if hasattr(signer, "check_client") else None
            if error:
                self._close_quietly(signer)
                raise LighterError(f"API key check failed: {self._scrub(error)}")
            self._signer_instance = signer
        return self._signer_instance

    def _api_client(self):
        """One shared SDK ApiClient, built on the client's event loop.

        ``lighter.ApiClient`` opens an aiohttp session in its constructor, which
        requires a running event loop, and the session is bound to that loop;
        every API coroutine therefore runs on the same loop via :meth:`_call`.
        """
        if self._api_client_instance is None:
            import lighter  # lazy

            async def build():
                return lighter.ApiClient(lighter.Configuration(host=self.base_url))

            self._api_client_instance = self._run(build())
        return self._api_client_instance

    def _account_api(self):
        if self._injected_account_api is not None:
            return self._injected_account_api
        if self._account_api_instance is None:
            import lighter  # lazy

            self._account_api_instance = lighter.AccountApi(self._api_client())
        return self._account_api_instance

    def _order_api(self):
        if self._injected_order_api is not None:
            return self._injected_order_api
        if self._order_api_instance is None:
            import lighter  # lazy

            self._order_api_instance = lighter.OrderApi(self._api_client())
        return self._order_api_instance

    # ------------------------------------------------------------------
    # Public market data (urllib, no SDK / credentials)
    # ------------------------------------------------------------------

    def _opener(self):
        # One keep-alive opener per client: mark-price polls every loop
        # reuse the TLS connection instead of handshaking each time.
        opener = getattr(self, '_http_opener', None)
        if opener is None:
            opener = urllib.request.build_opener(urllib.request.HTTPSHandler())
            opener.addheaders = [('Connection', 'keep-alive')]
            self._http_opener = opener
        return opener

    def _get_json(self, path: str) -> dict:
        url = f"{self.base_url}{path}"
        try:
            with self._opener().open(url, timeout=15) as response:
                return json.load(response)
        except LighterError:
            raise
        except Exception as exc:  # URLError, JSON errors, timeouts, ...
            raise LighterError(f"GET {path} failed: {self._scrub(exc)}") from exc

    def _fetch_market(self) -> dict:
        # Once the market id is known, fetch only that market (~2 KB)
        # instead of the full list (~440 KB) on every mark-price poll.
        cached = self._market_cache or {}
        suffix = f"?market_id={cached['market_index']}" if cached.get('market_index') is not None else ""
        payload = self._get_json(f"/api/v1/orderBookDetails{suffix}")
        details = payload.get("order_book_details") or []
        for entry in details:
            if entry.get("symbol") == self.symbol:
                status = entry.get("status")
                if status != "active":
                    raise LighterError(
                        f"market {self.symbol} is not active (status={status!r})"
                    )
                return {
                    "symbol": entry["symbol"],
                    "market_index": int(entry["market_id"]),
                    "size_decimals": int(entry["size_decimals"]),
                    "price_decimals": int(entry["price_decimals"]),
                    "min_base_amount": float(entry["min_base_amount"]),
                    "min_quote_amount": float(entry["min_quote_amount"]),
                    "mark_price": float(entry["mark_price"]),
                    "index_price": float(entry["index_price"]),
                    "status": status,
                }
        raise LighterError(f"market {self.symbol} not found on Lighter")

    def market(self) -> dict:
        """Market metadata for the configured symbol (cached after first call).

        Note the cached ``mark_price``/``index_price`` are as of the first
        fetch; use :meth:`mark_price` for a fresh price.
        """
        if self._market_cache is None:
            self._market_cache = self._fetch_market()
        return dict(self._market_cache)

    def mark_price(self) -> float:
        """Fresh mark price (never served from the market cache)."""
        return self._fetch_market()["mark_price"]

    # ------------------------------------------------------------------
    # Authenticated reads
    # ------------------------------------------------------------------

    def _auth_token_value(self) -> str:
        now = time.time()
        if (
            self._auth_token is not None
            and now - self._auth_token_created_at < _AUTH_TOKEN_REFRESH_AFTER_SECONDS
        ):
            return self._auth_token
        if self._injected_signer is None and not self._has_credentials():
            # Only reachable when API objects were injected (tests); the real
            # SDK endpoints require a token, so fail loudly otherwise.
            if self._injected_account_api is not None or self._injected_order_api is not None:
                return ""
            raise LighterError(
                "Lighter credentials required for this operation "
                "(account_index, api_key_index, api_private_key)"
            )
        try:
            signer = self._signer()
            if self.api_key_index is not None and self._injected_signer is None:
                result = signer.create_auth_token_with_expiry(api_key_index=int(self.api_key_index))
            else:
                result = signer.create_auth_token_with_expiry()
        except LighterError:
            raise
        except Exception as exc:
            raise LighterError(f"create_auth_token failed: {self._scrub(exc)}") from exc
        # SDK returns (token, error); tolerate a bare string too.
        if isinstance(result, tuple):
            token, error = (list(result) + [None, None])[:2]
        else:
            token, error = result, None
        if error:
            raise LighterError(f"create_auth_token failed: {self._scrub(error)}")
        if not token:
            raise LighterError("create_auth_token returned an empty token")
        self._auth_token = token
        self._auth_token_created_at = now
        return token

    def _require_account_index(self) -> int:
        if self.account_index is None:
            raise LighterError("account_index required for this operation")
        return self.account_index

    def _detailed_account(self):
        account_index = self._require_account_index()
        try:
            # AccountApi.account is a public endpoint (no auth parameter in the
            # SDK) and a coroutine: run it on the client's loop.
            result = self._call(
                self._account_api().account,
                by="index",
                value=str(account_index),
            )
        except LighterError:
            raise
        except Exception as exc:
            raise LighterError(f"account lookup failed: {self._scrub(exc)}") from exc
        accounts = getattr(result, "accounts", None)
        if accounts is None and isinstance(result, dict):
            accounts = result.get("accounts")
        if not accounts:
            raise LighterError(f"account {account_index} not found")
        return accounts[0]

    def account(self) -> dict:
        """Free (available) balance and total collateral, in USDC."""
        detailed = self._detailed_account()
        return {
            "free_usdc": float(detailed.available_balance),
            "collateral": float(detailed.collateral),
        }

    def account_and_position(self) -> dict:
        """Free balance + open position from ONE detailed-account call.

        The bot loop needs both every cycle; fetching them separately
        doubled the authenticated read traffic.
        """
        detailed = self._detailed_account()
        return {
            "free_usdc": float(detailed.available_balance),
            "collateral": float(detailed.collateral),
            "position": self._parse_position(detailed),
        }

    def position(self) -> dict | None:
        """Open position in the configured market, or None if flat."""
        return self._parse_position(self._detailed_account())

    def _parse_position(self, detailed) -> dict | None:
        market_index = self.market()["market_index"]
        for pos in getattr(detailed, "positions", None) or []:
            if int(pos.market_id) != market_index:
                continue
            size = float(pos.position)
            if size == 0:
                return None
            return {
                "long": int(pos.sign) > 0,
                "size": size,
                "entry_price": float(pos.avg_entry_price),
                "margin": _opt_float(getattr(pos, "allocated_margin", None)),
                "unrealized_pnl": _opt_float(getattr(pos, "unrealized_pnl", None)),
                "margin_mode": _opt_int(getattr(pos, "margin_mode", None)),
                "initial_margin_fraction": _opt_int(
                    getattr(pos, "initial_margin_fraction", None)
                ),
            }
        return None

    def open_orders(self) -> list[dict]:
        """Active orders in the configured market."""
        account_index = self._require_account_index()
        market_index = self.market()["market_index"]
        token = self._auth_token_value()
        try:
            result = self._call(
                self._order_api().account_active_orders,
                authorization=token,
                account_index=int(account_index),
                market_id=int(market_index),
            )
        except LighterError:
            raise
        except Exception as exc:
            raise LighterError(f"account_active_orders failed: {self._scrub(exc)}") from exc
        orders = getattr(result, "orders", None)
        if orders is None and isinstance(result, dict):
            orders = result.get("orders")
        parsed = []
        for order in orders or []:
            parsed.append(
                {
                    "order_index": int(order.order_index),
                    "client_order_index": int(order.client_order_index),
                    "type": str(order.type),
                    "is_ask": bool(order.is_ask),
                    "reduce_only": bool(order.reduce_only),
                    "trigger_price": float(order.trigger_price),
                    "price": float(order.price),
                    "remaining_base_amount": float(order.remaining_base_amount),
                    "status": str(order.status),
                }
            )
        return parsed

    # ------------------------------------------------------------------
    # Signed writes (async SDK, wrapped synchronously)
    # ------------------------------------------------------------------

    def _scrub(self, value) -> str:
        text = str(value)
        if self._api_private_key:
            text = text.replace(str(self._api_private_key), "<redacted>")
        return text

    def _event_loop(self):
        """The client's dedicated event loop, running on its own thread.

        The SDK signer and its aiohttp session are bound to the loop that
        created them, so every SDK coroutine runs on this one loop for the
        client's lifetime instead of a fresh ``asyncio.run`` per call.
        """
        if self._loop is None:
            self._loop = asyncio.new_event_loop()
            self._loop_thread = threading.Thread(
                target=self._loop.run_forever, name='lighter-client-loop', daemon=True)
            self._loop_thread.start()
        return self._loop

    def _run(self, coro):
        """Run an SDK coroutine to completion from synchronous code.

        Calls are expected to be sequential (the signer's nonce manager is
        stateful), so this wrapper is not safe for concurrent order placement.
        """
        future = asyncio.run_coroutine_threadsafe(coro, self._event_loop())
        return future.result(timeout=60)

    def _call(self, method, *args, **kwargs):
        """Call an SDK API method, awaiting it on the client's loop when async.

        The real ``AccountApi`` / ``OrderApi`` methods are coroutines; injected
        test doubles may be plain functions, so both are accepted.
        """
        result = method(*args, **kwargs)
        if inspect.isawaitable(result):
            result = self._run(result)
        return result

    @staticmethod
    def _close_quietly(obj):
        close = getattr(obj, "close", None)
        if close is None:
            return None
        try:
            return close()
        except Exception:  # pragma: no cover - best effort on shutdown
            return None

    def close(self) -> None:
        """Close the SDK HTTP sessions and stop the client's event loop."""
        if self._loop is None:
            return
        for obj in (self._signer_instance, self._api_client_instance):
            if obj is None:
                continue
            result = self._close_quietly(obj)
            if inspect.isawaitable(result):
                try:
                    self._run(result)
                except Exception:  # pragma: no cover
                    pass
        self._signer_instance = self._api_client_instance = None
        self._account_api_instance = self._order_api_instance = None
        self._loop.call_soon_threadsafe(self._loop.stop)
        if self._loop_thread is not None:
            self._loop_thread.join(timeout=5)
        self._loop.close()
        self._loop = self._loop_thread = None

    def _send(self, coro, what: str) -> str | None:
        """Await an SDK order call, unwrapping its (tx, response, error) tuple.

        Returns the tx hash (or None if the response carries none).
        """
        try:
            result = self._run(coro)
        except LighterError:
            raise
        except Exception as exc:
            raise LighterError(f"{what} failed: {self._scrub(exc)}") from exc
        if not isinstance(result, tuple) or len(result) != 3:
            raise LighterError(f"{what} returned unexpected result: {self._scrub(result)!r}")
        _tx, response, error = result
        if error:
            raise LighterError(f"{what} failed: {self._scrub(error)}")
        if response is None:
            return None
        code = getattr(response, "code", None)
        if code is not None and int(code) != 200:
            message = getattr(response, "message", "")
            raise LighterError(f"{what} rejected (code {code}): {self._scrub(message)}")
        return getattr(response, "tx_hash", None)

    def _next_client_order_index(self) -> int:
        # Time-based (microseconds since epoch, well below 2**48) and forced
        # strictly increasing so rapid successive calls never collide.
        with self._lock:
            candidate = int(time.time() * 1_000_000) % (1 << 48)
            if candidate <= self._last_client_order_index:
                candidate = self._last_client_order_index + 1
            self._last_client_order_index = candidate
            return candidate

    def _scaled_size(self, size: float) -> int:
        market = self.market()
        scaled = scale_size(size, market["size_decimals"])
        if scaled <= 0:
            raise LighterError(
                f"size {size} is below one size tick for {self.symbol} "
                f"(size_decimals={market['size_decimals']})"
            )
        return scaled

    def set_leverage(self, leverage: int, isolated: bool = True) -> None:
        if int(leverage) < 1:
            raise LighterError(f"leverage must be >= 1, got {leverage}")
        market_index = self.market()["market_index"]
        margin_mode = ISOLATED_MARGIN_MODE if isolated else CROSS_MARGIN_MODE
        self._send(
            self._signer().update_leverage(market_index, margin_mode, int(leverage)),
            "update_leverage",
        )

    def market_order(
        self,
        is_buy: bool,
        size: float,
        worst_price: float,
        reduce_only: bool = False,
        client_order_index: int | None = None,
    ) -> dict:
        """Market order bounded by ``worst_price`` (avg execution price cap).

        The bound is rounded to the tick so it never exceeds the requested
        worst price (buy: floor, sell: ceiling).
        """
        market = self.market()
        if worst_price <= 0:
            raise LighterError(f"worst_price must be positive, got {worst_price}")
        scaled_price = scale_price(
            worst_price, market["price_decimals"], "down" if is_buy else "up"
        )
        if scaled_price <= 0:
            raise LighterError(f"worst_price {worst_price} scales to zero")
        coi = (
            self._next_client_order_index()
            if client_order_index is None
            else int(client_order_index)
        )
        tx_hash = self._send(
            self._signer().create_market_order(
                market["market_index"],
                coi,
                self._scaled_size(size),
                scaled_price,
                not is_buy,  # is_ask
                reduce_only,
            ),
            "create_market_order",
        )
        return {"client_order_index": coi, "tx_hash": tx_hash}

    def place_stop(
        self,
        position_long: bool,
        size: float,
        trigger_price: float,
        client_order_index: int | None = None,
    ) -> dict:
        """Reduce-only stop-loss closing the position at ``trigger_price``.

        Execution is bounded 0.5% through the trigger (see
        :func:`_stop_price_bound`).
        """
        market = self.market()
        if trigger_price <= 0:
            raise LighterError(f"trigger_price must be positive, got {trigger_price}")
        coi = (
            self._next_client_order_index()
            if client_order_index is None
            else int(client_order_index)
        )
        tx_hash = self._send(
            self._signer().create_sl_order(
                market["market_index"],
                coi,
                self._scaled_size(size),
                scale_price(trigger_price, market["price_decimals"], "nearest"),
                _stop_price_bound(trigger_price, position_long, market["price_decimals"]),
                position_long,  # is_ask: closing a long means selling
                True,  # reduce_only
            ),
            "create_sl_order",
        )
        return {"client_order_index": coi, "tx_hash": tx_hash}

    def modify_stop(
        self,
        order_index: int,
        size: float,
        trigger_price: float,
        position_long: bool,
    ) -> dict:
        """Move an existing stop order to a new size/trigger (same bound logic)."""
        market = self.market()
        if trigger_price <= 0:
            raise LighterError(f"trigger_price must be positive, got {trigger_price}")
        tx_hash = self._send(
            self._signer().modify_order(
                market["market_index"],
                int(order_index),
                self._scaled_size(size),
                _stop_price_bound(trigger_price, position_long, market["price_decimals"]),
                scale_price(trigger_price, market["price_decimals"], "nearest"),
            ),
            "modify_order",
        )
        return {"tx_hash": tx_hash}

    def cancel_order(self, order_index: int) -> dict:
        market_index = self.market()["market_index"]
        tx_hash = self._send(
            self._signer().cancel_order(market_index, int(order_index)),
            "cancel_order",
        )
        return {"tx_hash": tx_hash}
