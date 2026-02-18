"""
Kalshi MCP Server
==================

Exposes Kalshi prediction market data and trading to Claude via the
Model Context Protocol (MCP).

Free tier  (no credentials required):
  • get_markets             — browse open markets
  • get_market_details      — odds, volume, order book for a specific market
  • get_market_price_history — OHLC candlestick data

Pro tier   (requires KALSHI_API_KEY + KALSHI_PRIVATE_KEY_PATH):
  • get_portfolio           — account balance and open positions
  • place_order             — buy YES/NO contracts (dry-run confirmation step)
  • get_order_history       — recent fills and settlements

Environment variables:
  KALSHI_API_KEY            Kalshi API key UUID (pro tier)
  KALSHI_PRIVATE_KEY_PATH   Path to RSA private key PEM file (pro tier)
  KALSHI_PRIVATE_KEY_PEM    PEM string (alternative to file path)
"""

from __future__ import annotations

import os
import traceback
from datetime import datetime, timezone
from typing import Any, Dict, Optional

from mcp.server.fastmcp import FastMCP

from .auth import KalshiAuth
from .client import KalshiAPIError, KalshiClient

# ── Server initialization ────────────────────────────────────────────────────

mcp = FastMCP(
    name="kalshi",
    instructions=(
        "This server provides access to Kalshi prediction markets. "
        "You can browse markets, get live odds and price history, "
        "and—with pro credentials—view your portfolio and place orders. "
        "Always use dry_run=true first when placing orders so the user "
        "can review and confirm before execution."
    ),
)

# ── Auth / client factory ────────────────────────────────────────────────────


def _build_client() -> KalshiClient:
    """Build a KalshiClient, with auth if credentials are available."""
    api_key = os.environ.get("KALSHI_API_KEY", "").strip()
    key_path = os.environ.get("KALSHI_PRIVATE_KEY_PATH", "").strip()
    key_pem = os.environ.get("KALSHI_PRIVATE_KEY_PEM", "").strip()

    auth: Optional[KalshiAuth] = None
    if api_key and (key_path or key_pem):
        try:
            auth = KalshiAuth(
                api_key=api_key,
                private_key_path=key_path or None,
                private_key_pem=key_pem or None,
            )
        except Exception as exc:
            # Auth failure is non-fatal; server degrades to free tier
            print(f"[kalshi-mcp] Auth init failed (free-tier only): {exc}")

    return KalshiClient(auth=auth)


def _tier() -> str:
    """Return 'pro' if credentials are present, else 'free'."""
    api_key = os.environ.get("KALSHI_API_KEY", "").strip()
    key_path = os.environ.get("KALSHI_PRIVATE_KEY_PATH", "").strip()
    key_pem = os.environ.get("KALSHI_PRIVATE_KEY_PEM", "").strip()
    return "pro" if (api_key and (key_path or key_pem)) else "free"


def _format_market(m: Dict[str, Any]) -> str:
    """Format a single market dict into a human-readable string."""
    yes_bid = m.get("yes_bid") or m.get("yes_ask") or "N/A"
    yes_ask = m.get("yes_ask") or "N/A"
    no_bid = m.get("no_bid") or m.get("no_ask") or "N/A"
    no_ask = m.get("no_ask") or "N/A"
    volume = m.get("volume", 0) or 0
    open_interest = m.get("open_interest", 0) or 0

    close_time = m.get("close_time", "")
    if close_time:
        try:
            dt = datetime.fromisoformat(close_time.replace("Z", "+00:00"))
            close_time = dt.strftime("%Y-%m-%d %H:%M UTC")
        except Exception:
            pass

    lines = [
        f"Ticker:       {m.get('ticker', 'N/A')}",
        f"Title:        {m.get('title', 'N/A')}",
        f"Subtitle:     {m.get('subtitle', '')}",
        f"Status:       {m.get('status', 'N/A')}",
        f"YES bid/ask:  {yes_bid}¢ / {yes_ask}¢",
        f"NO  bid/ask:  {no_bid}¢ / {no_ask}¢",
        f"Volume:       {volume:,} contracts",
        f"Open interest:{open_interest:,} contracts",
        f"Closes:       {close_time}",
        f"Result:       {m.get('result', 'pending')}",
    ]
    return "\n".join(lines)


# ── FREE TIER TOOLS ──────────────────────────────────────────────────────────


@mcp.tool()
def get_markets(
    status: str = "open",
    series_ticker: str = "",
    event_ticker: str = "",
    limit: int = 20,
    cursor: str = "",
) -> str:
    """
    List Kalshi prediction markets with optional filters.

    This is a FREE TIER tool — no credentials required.

    Args:
        status: Filter by market status. One of: "open", "closed", "settled".
                Default: "open".
        series_ticker: Filter by series, e.g. "KXBTC15M" for BTC 15-min markets,
                       "KXINX" for S&P 500, "NASDAQ100D" for Nasdaq daily.
        event_ticker: Filter by event ticker for grouped markets.
        limit: Number of markets to return (1–200). Default: 20.
        cursor: Pagination cursor from a previous response for next page.

    Returns:
        Formatted list of markets with prices, volume, and close times.

    Examples:
        get_markets()                              # all open markets
        get_markets(series_ticker="KXBTC15M")      # BTC 15-min markets
        get_markets(status="settled", limit=10)    # recently settled markets
    """
    try:
        with _build_client() as client:
            data = client.get_markets(
                status=status,
                series_ticker=series_ticker or None,
                event_ticker=event_ticker or None,
                limit=max(1, min(limit, 200)),
                cursor=cursor or None,
            )

        markets = data.get("markets", [])
        if not markets:
            return f"No markets found for the given filters (status={status!r})."

        next_cursor = data.get("cursor", "")
        lines = [f"Found {len(markets)} market(s):\n"]
        for i, m in enumerate(markets, 1):
            lines.append(f"─── Market {i} ───")
            lines.append(_format_market(m))
            lines.append("")

        if next_cursor:
            lines.append(f"More results available. Pass cursor={next_cursor!r} for next page.")

        return "\n".join(lines)

    except KalshiAPIError as exc:
        return f"Kalshi API error {exc.status_code}: {exc.detail}"
    except Exception as exc:
        return f"Error: {exc}\n{traceback.format_exc()}"


@mcp.tool()
def get_market_details(ticker: str, include_orderbook: bool = True) -> str:
    """
    Get full details for a specific Kalshi market, including live odds,
    volume, settlement info, and optionally the current order book.

    This is a FREE TIER tool — no credentials required.

    Args:
        ticker: The market ticker, e.g. "KXBTC15M-24NOV1913-T10000".
                Find tickers using get_markets().
        include_orderbook: Whether to fetch and include the live order book.
                           Default: True.

    Returns:
        Full market details including prices, volume, rules, and order book.
    """
    try:
        with _build_client() as client:
            data = client.get_market(ticker)
            market = data.get("market", data)  # v2 wraps in "market" key

            ob_text = ""
            if include_orderbook:
                try:
                    ob_data = client.get_orderbook(ticker)
                    ob = ob_data.get("orderbook", ob_data)
                    yes_levels = ob.get("yes", [])[:5]
                    no_levels = ob.get("no", [])[:5]
                    ob_lines = ["\nOrder Book (top 5 levels):"]
                    ob_lines.append("  YES side (bids):  " + ", ".join(
                        f"{p}¢×{s}" for p, s in yes_levels
                    ) if yes_levels else "  YES side: empty")
                    ob_lines.append("  NO  side (bids):  " + ", ".join(
                        f"{p}¢×{s}" for p, s in no_levels
                    ) if no_levels else "  NO  side: empty")
                    ob_text = "\n".join(ob_lines)
                except Exception as ob_exc:
                    ob_text = f"\nOrder Book: unavailable ({ob_exc})"

        lines = [
            _format_market(market),
            f"Rules:        {market.get('rules_primary', 'N/A')}",
            f"Category:     {market.get('category', 'N/A')}",
            f"Market type:  {market.get('market_type', 'N/A')}",
            f"Tick size:    {market.get('tick_size', 'N/A')}¢",
            f"Notional val: ${(market.get('notional_value', 100)) / 100:.2f} per contract",
        ]

        if ob_text:
            lines.append(ob_text)

        return "\n".join(lines)

    except KalshiAPIError as exc:
        return f"Kalshi API error {exc.status_code}: {exc.detail}"
    except Exception as exc:
        return f"Error fetching market {ticker!r}: {exc}"


@mcp.tool()
def get_market_price_history(
    ticker: str,
    period_interval: int = 60,
    lookback_hours: int = 24,
) -> str:
    """
    Get OHLC (open/high/low/close) candlestick price history for a Kalshi market.

    This is a FREE TIER tool — no credentials required.

    Args:
        ticker: The market ticker, e.g. "KXBTC15M-24NOV1913-T10000".
        period_interval: Candle period in minutes. Options: 1 (1-min), 60 (1-hour),
                         1440 (daily). Default: 60 (hourly).
        lookback_hours: How many hours of history to fetch (1–168). Default: 24.

    Returns:
        Table of OHLC candlestick data with timestamps.

    Examples:
        get_market_price_history("KXBTC15M-24NOV1913-T10000")
        get_market_price_history("KXBTC15M-24NOV1913-T10000", period_interval=1, lookback_hours=1)
    """
    import time

    if period_interval not in (1, 60, 1440):
        return "Error: period_interval must be 1 (minute), 60 (hourly), or 1440 (daily)."
    lookback_hours = max(1, min(lookback_hours, 168))

    now = int(time.time())
    start_ts = now - (lookback_hours * 3600)

    try:
        with _build_client() as client:
            data = client.get_candlesticks(
                ticker=ticker,
                start_ts=start_ts,
                end_ts=now,
                period_interval=period_interval,
            )

        candles = data.get("candlesticks", [])
        if not candles:
            return (
                f"No price history found for {ticker!r} "
                f"in the last {lookback_hours}h. "
                "The market may be too new or the period_interval may be too coarse."
            )

        period_name = {1: "1-min", 60: "1-hour", 1440: "daily"}[period_interval]
        lines = [
            f"Price history for {ticker} ({period_name} candles, last {lookback_hours}h):",
            f"{'Timestamp':<22} {'Open':>6} {'High':>6} {'Low':>6} {'Close':>6} {'Volume':>10}",
            "─" * 62,
        ]

        for c in candles:
            ts = c.get("end_period_ts") or c.get("ts") or 0
            try:
                dt_str = datetime.fromtimestamp(ts, tz=timezone.utc).strftime(
                    "%Y-%m-%d %H:%M UTC"
                )
            except Exception:
                dt_str = str(ts)

            o = c.get("open", {})
            h = c.get("high", {})
            lo = c.get("low", {})
            cl = c.get("close", {})

            # yes_price is in cents
            def yp(d: Any) -> str:
                v = d.get("yes_price") if isinstance(d, dict) else None
                return f"{v}¢" if v is not None else "N/A"

            vol = c.get("volume", 0)
            lines.append(
                f"{dt_str:<22} {yp(o):>6} {yp(h):>6} {yp(lo):>6} {yp(cl):>6} {vol:>10,}"
            )

        return "\n".join(lines)

    except KalshiAPIError as exc:
        return f"Kalshi API error {exc.status_code}: {exc.detail}"
    except Exception as exc:
        return f"Error fetching price history for {ticker!r}: {exc}"


# ── PRO TIER TOOLS ───────────────────────────────────────────────────────────


@mcp.tool()
def get_portfolio() -> str:
    """
    View your Kalshi account balance and open positions.

    PRO TIER — requires KALSHI_API_KEY and KALSHI_PRIVATE_KEY_PATH.

    Returns:
        Account balance (USD) and a list of open positions with current P&L.
    """
    try:
        with _build_client() as client:
            bal_data = client.get_balance()
            pos_data = client.get_positions(limit=100)

        balance_cents = bal_data.get("balance", 0)
        balance = f"${balance_cents / 100:.2f}"

        positions = pos_data.get("market_positions", [])

        lines = [
            f"Account Balance: {balance}",
            f"Open Positions:  {len(positions)}",
            "",
        ]

        if not positions:
            lines.append("No open positions.")
        else:
            lines.append(
                f"{'Ticker':<40} {'Side':<6} {'Qty':>6} {'Avg¢':>6} {'Curr¢':>6} {'P&L':>10}"
            )
            lines.append("─" * 80)
            for p in positions:
                ticker = p.get("market_id", p.get("ticker", "N/A"))
                qty = p.get("position", 0)
                if qty == 0:
                    continue
                side = "YES" if qty > 0 else "NO"
                qty_abs = abs(qty)

                # Avg entry (resting_orders_count, total_traded, etc. vary by API version)
                avg_price = p.get("market_exposure", 0)
                curr_yes = p.get("yes_price", "?")

                # Rough P&L calc if we have avg and current
                pnl_str = "N/A"
                if isinstance(curr_yes, (int, float)) and avg_price:
                    if qty > 0:  # YES position
                        pnl = (curr_yes - avg_price) * qty_abs / 100
                    else:  # NO position
                        pnl = (avg_price - (100 - curr_yes)) * qty_abs / 100
                    pnl_str = f"${pnl:.2f}"

                lines.append(
                    f"{ticker:<40} {side:<6} {qty_abs:>6} {avg_price:>6} "
                    f"{curr_yes!s:>6} {pnl_str:>10}"
                )

        return "\n".join(lines)

    except PermissionError as exc:
        return f"⚠️  {exc}"
    except KalshiAPIError as exc:
        return f"Kalshi API error {exc.status_code}: {exc.detail}"
    except Exception as exc:
        return f"Error fetching portfolio: {exc}"


@mcp.tool()
def place_order(
    ticker: str,
    side: str,
    count: int,
    price_cents: int,
    dry_run: bool = True,
) -> str:
    """
    Place a YES or NO order on a Kalshi market.

    PRO TIER — requires KALSHI_API_KEY and KALSHI_PRIVATE_KEY_PATH.

    IMPORTANT: Always call with dry_run=true first to preview the order.
    Show the preview to the user and get explicit confirmation before calling
    again with dry_run=false to actually submit.

    Args:
        ticker: Market ticker, e.g. "KXBTC15M-24NOV1913-T10000".
                Find tickers using get_markets().
        side: Which side to buy. Must be "yes" or "no".
              "yes" = you think the event WILL happen.
              "no"  = you think the event WILL NOT happen.
        count: Number of contracts to buy (each contract pays $1 if you win).
               Minimum: 1.
        price_cents: Limit price per contract in cents (1–99).
                     This is the max you'll pay. 50¢ = 50% implied probability.
                     Cost per contract = price_cents cents.
                     Payout if correct = 100 cents ($1.00).
        dry_run: If True (default), preview the order without submitting it.
                 Always start with dry_run=True and confirm with the user first!

    Returns:
        Order preview (dry_run=True) or order confirmation (dry_run=False).

    Examples:
        # Preview: buy 10 YES contracts at 65¢ each
        place_order("KXBTC15M-...", "yes", 10, 65, dry_run=True)

        # Execute after user confirmation:
        place_order("KXBTC15M-...", "yes", 10, 65, dry_run=False)
    """
    try:
        with _build_client() as client:
            result = client.place_order(
                ticker=ticker,
                side=side,
                count=count,
                price_cents=price_cents,
                dry_run=dry_run,
            )

        if dry_run:
            return (
                f"📋 ORDER PREVIEW (not submitted):\n"
                f"  Ticker:         {result['ticker']}\n"
                f"  Side:           {result['side'].upper()}\n"
                f"  Contracts:      {result['count']}\n"
                f"  Limit price:    {result['price_cents']}¢ ({result['price_display']})\n"
                f"  Estimated cost: {result['estimated_cost_display']}\n"
                f"  Max payout:     {result['max_payout_display']}\n"
                f"  Max profit:     ${(result['max_payout_cents'] - result['estimated_cost_cents']) / 100:.2f}\n"
                f"\n{result['message']}\n"
                f"\n✅ To execute: call place_order again with dry_run=false"
            )

        # Live order response
        order = result.get("order", result)
        status = order.get("status", "unknown")
        order_id = order.get("order_id", order.get("client_order_id", "N/A"))
        filled = order.get("count_filled", 0)
        remaining = order.get("count_unfilled", 0)
        avg_price = order.get("avg_price", "N/A")

        return (
            f"✅ ORDER SUBMITTED:\n"
            f"  Order ID:   {order_id}\n"
            f"  Ticker:     {ticker}\n"
            f"  Side:       {side.upper()}\n"
            f"  Status:     {status}\n"
            f"  Filled:     {filled} of {count} contracts\n"
            f"  Remaining:  {remaining} contracts\n"
            f"  Avg price:  {avg_price}¢"
        )

    except PermissionError as exc:
        return f"⚠️  {exc}"
    except ValueError as exc:
        return f"Invalid order parameters: {exc}"
    except KalshiAPIError as exc:
        return f"Kalshi API error {exc.status_code}: {exc.detail}"
    except Exception as exc:
        return f"Error placing order: {exc}"


@mcp.tool()
def get_order_history(
    include_fills: bool = True,
    include_settlements: bool = True,
    include_open_orders: bool = True,
    ticker: str = "",
    limit: int = 25,
) -> str:
    """
    Get your recent Kalshi order history, fills (executed trades), and settlements.

    PRO TIER — requires KALSHI_API_KEY and KALSHI_PRIVATE_KEY_PATH.

    Args:
        include_fills: Include recently executed trades. Default: True.
        include_settlements: Include recently settled contracts. Default: True.
        include_open_orders: Include currently open (resting) orders. Default: True.
        ticker: Filter to a specific market ticker (optional).
        limit: Number of records per section (1–100). Default: 25.

    Returns:
        Formatted history of fills, settlements, and open orders.
    """
    try:
        limit = max(1, min(limit, 100))
        sections = []

        with _build_client() as client:

            if include_fills:
                fills_data = client.get_fills(limit=limit, ticker=ticker or None)
                fills = fills_data.get("fills", [])
                if fills:
                    lines = ["📊 Recent Fills (Executed Trades):", "─" * 60]
                    for f in fills:
                        ts_raw = f.get("created_time", "")
                        try:
                            dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                            ts_str = dt.strftime("%Y-%m-%d %H:%M UTC")
                        except Exception:
                            ts_str = ts_raw

                        side = f.get("side", "?").upper()
                        cnt = f.get("count", 0)
                        price = f.get("yes_price", "?")
                        cost = cnt * int(price) / 100 if isinstance(price, int) else "?"
                        lines.append(
                            f"  {ts_str}  {f.get('ticker', 'N/A'):<35}"
                            f"  {side} {cnt}×{price}¢  "
                            f"  cost=${cost if isinstance(cost, str) else f'{cost:.2f}'}"
                        )
                    sections.append("\n".join(lines))
                else:
                    sections.append("📊 Recent Fills: none")

            if include_settlements:
                sett_data = client.get_settlements(limit=limit)
                settlements = sett_data.get("settlements", [])
                if settlements:
                    lines = ["💰 Recent Settlements:", "─" * 60]
                    for s in settlements:
                        ts_raw = s.get("settled_time", "")
                        try:
                            dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                            ts_str = dt.strftime("%Y-%m-%d %H:%M UTC")
                        except Exception:
                            ts_str = ts_raw

                        revenue = s.get("revenue", 0)
                        pnl = (revenue or 0) / 100
                        result = "✅ WON" if pnl > 0 else "❌ LOST"
                        lines.append(
                            f"  {ts_str}  {s.get('ticker', 'N/A'):<35}"
                            f"  {result}  P&L: ${pnl:.2f}"
                        )
                    sections.append("\n".join(lines))
                else:
                    sections.append("💰 Recent Settlements: none")

            if include_open_orders:
                orders_data = client.get_orders(
                    status="resting", ticker=ticker or None, limit=limit
                )
                orders = orders_data.get("orders", [])
                if orders:
                    lines = ["📋 Open (Resting) Orders:", "─" * 60]
                    for o in orders:
                        side = o.get("side", "?").upper()
                        cnt = o.get("count", 0)
                        price = o.get("yes_price", o.get("no_price", "?"))
                        filled = o.get("count_filled", 0)
                        lines.append(
                            f"  {o.get('ticker', 'N/A'):<35}"
                            f"  {side} {cnt}×{price}¢  "
                            f"  filled={filled}/{cnt}  "
                            f"  id={o.get('order_id', 'N/A')[:8]}…"
                        )
                    sections.append("\n".join(lines))
                else:
                    sections.append("📋 Open Orders: none")

        return "\n\n".join(sections) if sections else "No order history found."

    except PermissionError as exc:
        return f"⚠️  {exc}"
    except KalshiAPIError as exc:
        return f"Kalshi API error {exc.status_code}: {exc.detail}"
    except Exception as exc:
        return f"Error fetching order history: {exc}"


# ── Status resource ──────────────────────────────────────────────────────────


@mcp.resource("kalshi://status")
def server_status() -> str:
    """Current server status and tier information."""
    tier = _tier()
    api_key = os.environ.get("KALSHI_API_KEY", "")

    lines = [
        "Kalshi MCP Server",
        f"Tier:    {'🔓 PRO (trading enabled)' if tier == 'pro' else '🆓 FREE (read-only)'}",
        f"API Key: {'configured (' + api_key[:8] + '…)' if api_key else 'not set'}",
        "",
        "Available tools:",
        "  ✅ get_markets             (free)",
        "  ✅ get_market_details      (free)",
        "  ✅ get_market_price_history (free)",
        f"  {'✅' if tier == 'pro' else '🔒'} get_portfolio          ({'pro' if tier != 'pro' else 'enabled'})",
        f"  {'✅' if tier == 'pro' else '🔒'} place_order            ({'pro' if tier != 'pro' else 'enabled'})",
        f"  {'✅' if tier == 'pro' else '🔒'} get_order_history      ({'pro' if tier != 'pro' else 'enabled'})",
    ]

    if tier == "free":
        lines += [
            "",
            "To unlock pro tier, set environment variables:",
            "  KALSHI_API_KEY=<your-api-key-uuid>",
            "  KALSHI_PRIVATE_KEY_PATH=/path/to/private_key.pem",
        ]

    return "\n".join(lines)


# ── Entry point ──────────────────────────────────────────────────────────────


def main() -> None:
    """Run the MCP server (stdio transport for Claude Desktop)."""
    mcp.run()


if __name__ == "__main__":
    main()
