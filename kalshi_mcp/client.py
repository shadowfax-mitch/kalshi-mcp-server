"""
Kalshi REST API Client
=======================

Thin, typed wrapper around the Kalshi Trade API v2.
Handles both authenticated (pro) and unauthenticated (free) endpoints.

Endpoints used:
  GET  /markets                           – list markets
  GET  /markets/{ticker}                  – market details
  GET  /markets/{ticker}/orderbook        – order book
  GET  /markets/{ticker}/candlesticks     – OHLC price history
  GET  /portfolio/balance                 – account balance
  GET  /portfolio/positions               – open positions
  GET  /portfolio/fills                   – order fills
  GET  /portfolio/settlements             – settled contracts
  POST /orders                            – place order
  GET  /orders                            – list orders
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Dict, List, Optional

import httpx

from .auth import KalshiAuth

BASE_URL = "https://api.elections.kalshi.com/trade-api/v2"
TIMEOUT = 15.0  # seconds


class KalshiAPIError(Exception):
    """Raised when the Kalshi API returns a non-2xx response."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"Kalshi API {status_code}: {detail}")


class KalshiClient:
    """
    Kalshi API client.

    Pass `auth` for authenticated endpoints (portfolio, trading).
    Leave `auth=None` for read-only / free-tier usage.
    """

    def __init__(self, auth: Optional[KalshiAuth] = None) -> None:
        self.auth = auth
        self._http = httpx.Client(timeout=TIMEOUT, base_url=BASE_URL)

    # ── Internal helpers ─────────────────────────────────────────────────────

    def _headers(self, method: str, endpoint: str) -> Dict[str, str]:
        if self.auth:
            return self.auth.headers_for(method, endpoint)
        return {"Content-Type": "application/json"}

    def _get(self, endpoint: str, params: Optional[Dict[str, Any]] = None) -> Any:
        headers = self._headers("GET", endpoint)
        resp = self._http.get(endpoint, headers=headers, params=params)
        return self._handle(resp)

    def _post(self, endpoint: str, body: Dict[str, Any]) -> Any:
        headers = self._headers("POST", endpoint)
        resp = self._http.post(endpoint, headers=headers, content=json.dumps(body))
        return self._handle(resp)

    @staticmethod
    def _handle(resp: httpx.Response) -> Any:
        if resp.is_success:
            return resp.json()
        try:
            detail = resp.json().get("message", resp.text)
        except Exception:
            detail = resp.text
        raise KalshiAPIError(resp.status_code, detail)

    def _require_auth(self, tool_name: str) -> None:
        if not self.auth:
            raise PermissionError(
                f"'{tool_name}' requires authentication. "
                "Configure KALSHI_API_KEY and KALSHI_PRIVATE_KEY_PATH in your environment "
                "to unlock pro-tier features (portfolio, trading)."
            )

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()

    # ── Markets (free tier) ──────────────────────────────────────────────────

    def get_markets(
        self,
        status: str = "open",
        series_ticker: Optional[str] = None,
        event_ticker: Optional[str] = None,
        limit: int = 20,
        cursor: Optional[str] = None,
        min_close_ts: Optional[int] = None,
        max_close_ts: Optional[int] = None,
    ) -> Dict[str, Any]:
        """List markets with optional filters."""
        params: Dict[str, Any] = {"status": status, "limit": min(limit, 200)}
        if series_ticker:
            params["series_ticker"] = series_ticker
        if event_ticker:
            params["event_ticker"] = event_ticker
        if cursor:
            params["cursor"] = cursor
        if min_close_ts:
            params["min_close_ts"] = min_close_ts
        if max_close_ts:
            params["max_close_ts"] = max_close_ts
        return self._get("/markets", params)

    def get_market(self, ticker: str) -> Dict[str, Any]:
        """Get full details for a single market."""
        return self._get(f"/markets/{ticker}")

    def get_orderbook(self, ticker: str, depth: int = 10) -> Dict[str, Any]:
        """Get the current order book for a market."""
        return self._get(f"/markets/{ticker}/orderbook", {"depth": depth})

    def get_candlesticks(
        self,
        ticker: str,
        start_ts: int,
        end_ts: int,
        period_interval: int = 60,
    ) -> Dict[str, Any]:
        """
        Get OHLC candlestick data for a market.

        Args:
            ticker: Market ticker (e.g. "KXBTC15M-24NOV1913-T10000")
            start_ts: Start Unix timestamp (seconds)
            end_ts: End Unix timestamp (seconds)
            period_interval: Candle period in minutes: 1, 60, or 1440 (daily)
        """
        series_ticker = ticker.split("-")[0] if "-" in ticker else ticker
        params = {
            "start_ts": start_ts,
            "end_ts": end_ts,
            "period_interval": period_interval,
        }
        return self._get(
            f"/series/{series_ticker}/markets/{ticker}/candlesticks", params
        )

    # ── Portfolio (pro tier) ─────────────────────────────────────────────────

    def get_balance(self) -> Dict[str, Any]:
        """Get account balance. Requires authentication."""
        self._require_auth("get_portfolio")
        return self._get("/portfolio/balance")

    def get_positions(
        self,
        settlement_status: str = "unsettled",
        ticker: Optional[str] = None,
        limit: int = 100,
    ) -> Dict[str, Any]:
        """Get open positions. Requires authentication."""
        self._require_auth("get_portfolio")
        params: Dict[str, Any] = {
            "settlement_status": settlement_status,
            "limit": min(limit, 1000),
        }
        if ticker:
            params["ticker"] = ticker
        return self._get("/portfolio/positions", params)

    def get_fills(self, limit: int = 25, ticker: Optional[str] = None) -> Dict[str, Any]:
        """Get recent order fills (trades executed). Requires authentication."""
        self._require_auth("get_order_history")
        params: Dict[str, Any] = {"limit": min(limit, 1000)}
        if ticker:
            params["ticker"] = ticker
        return self._get("/portfolio/fills", params)

    def get_settlements(self, limit: int = 25) -> Dict[str, Any]:
        """Get recent settled contracts. Requires authentication."""
        self._require_auth("get_order_history")
        return self._get("/portfolio/settlements", {"limit": min(limit, 1000)})

    # ── Orders (pro tier) ────────────────────────────────────────────────────

    def place_order(
        self,
        ticker: str,
        side: str,
        count: int,
        price_cents: int,
        order_type: str = "limit",
        client_order_id: Optional[str] = None,
        dry_run: bool = False,
    ) -> Dict[str, Any]:
        """
        Place a buy order on a market.

        Args:
            ticker: Market ticker
            side: "yes" or "no"
            count: Number of contracts (each = $0.01–$0.99 at limit price)
            price_cents: Limit price per contract in cents (1–99)
            order_type: "limit" or "market"
            client_order_id: Optional idempotency key (UUID generated if omitted)
            dry_run: If True, preview the order without submitting it

        Returns:
            Order confirmation dict, or a preview dict if dry_run=True
        """
        self._require_auth("place_order")

        side = side.lower()
        if side not in ("yes", "no"):
            raise ValueError(f"side must be 'yes' or 'no', got {side!r}")
        if not 1 <= price_cents <= 99:
            raise ValueError(f"price_cents must be 1–99, got {price_cents}")
        if count < 1:
            raise ValueError(f"count must be >= 1, got {count}")

        if dry_run:
            total_cost_cents = count * price_cents
            return {
                "dry_run": True,
                "ticker": ticker,
                "side": side,
                "count": count,
                "price_cents": price_cents,
                "price_display": f"${price_cents / 100:.2f}",
                "estimated_cost_cents": total_cost_cents,
                "estimated_cost_display": f"${total_cost_cents / 100:.2f}",
                "max_payout_cents": count * 100,
                "max_payout_display": f"${count:.2f}",
                "message": (
                    f"DRY RUN — Order NOT submitted. "
                    f"To execute: call place_order again with dry_run=false. "
                    f"Buying {count}x {side.upper()} @ ${price_cents}¢ on {ticker}. "
                    f"Cost: ${total_cost_cents / 100:.2f} | "
                    f"Max payout: ${count:.2f}"
                ),
            }

        body: Dict[str, Any] = {
            "ticker": ticker,
            "action": "buy",
            "side": side,
            "count": count,
            "type": order_type,
            "client_order_id": client_order_id or str(uuid.uuid4()),
        }
        if order_type == "limit":
            if side == "yes":
                body["yes_price"] = price_cents
            else:
                body["no_price"] = price_cents

        return self._post("/orders", body)

    def get_orders(
        self,
        status: Optional[str] = None,
        ticker: Optional[str] = None,
        limit: int = 25,
    ) -> Dict[str, Any]:
        """List orders. Requires authentication."""
        self._require_auth("get_order_history")
        params: Dict[str, Any] = {"limit": min(limit, 1000)}
        if status:
            params["status"] = status
        if ticker:
            params["ticker"] = ticker
        return self._get("/orders", params)
