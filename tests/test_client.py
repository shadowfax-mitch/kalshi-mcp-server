"""
Tests for Kalshi MCP Server

Run: pytest tests/
"""

from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

import pytest

from kalshi_mcp.client import KalshiAPIError, KalshiClient
from kalshi_mcp.auth import KalshiAuth


# ── Helpers ──────────────────────────────────────────────────────────────────


def make_response(data: dict, status_code: int = 200):
    """Create a mock httpx response."""
    mock = MagicMock()
    mock.is_success = status_code < 400
    mock.status_code = status_code
    mock.json.return_value = data
    mock.text = json.dumps(data)
    return mock


# ── Auth tests ───────────────────────────────────────────────────────────────


class TestKalshiAuth:
    def test_missing_key_raises(self):
        with pytest.raises(ValueError, match="api_key is required"):
            KalshiAuth(api_key="", private_key_pem="fake")

    def test_missing_pem_raises(self):
        with pytest.raises(ValueError, match="Either private_key_path"):
            KalshiAuth(api_key="some-key")

    def test_bad_pem_raises(self):
        with pytest.raises(ValueError, match="Failed to parse"):
            KalshiAuth(api_key="some-key", private_key_pem="not-a-valid-pem")

    def test_missing_file_raises(self):
        with pytest.raises(FileNotFoundError):
            KalshiAuth(api_key="some-key", private_key_path="/nonexistent/key.pem")


# ── Client tests ─────────────────────────────────────────────────────────────


class TestKalshiClient:
    """Test KalshiClient without hitting the real API."""

    def test_unauthenticated_client(self):
        """Free-tier client creates without auth."""
        client = KalshiClient(auth=None)
        assert client.auth is None

    def test_pro_endpoint_requires_auth(self):
        """Pro endpoints raise PermissionError without auth."""
        client = KalshiClient(auth=None)
        with pytest.raises(PermissionError, match="requires authentication"):
            client.get_balance()

    def test_place_order_requires_auth(self):
        client = KalshiClient(auth=None)
        with pytest.raises(PermissionError):
            client.place_order("SOME-TICKER", "yes", 1, 50)

    def test_place_order_invalid_side(self):
        """Invalid side raises ValueError before auth check."""
        # We need auth to get past the auth check
        mock_auth = MagicMock()
        mock_auth.headers_for.return_value = {"Content-Type": "application/json"}
        client = KalshiClient(auth=mock_auth)
        with pytest.raises(ValueError, match="side must be 'yes' or 'no'"):
            client.place_order("TICKER", "maybe", 1, 50)

    def test_place_order_invalid_price(self):
        mock_auth = MagicMock()
        client = KalshiClient(auth=mock_auth)
        with pytest.raises(ValueError, match="price_cents must be 1–99"):
            client.place_order("TICKER", "yes", 1, 100)

    def test_place_order_invalid_count(self):
        mock_auth = MagicMock()
        client = KalshiClient(auth=mock_auth)
        with pytest.raises(ValueError, match="count must be >= 1"):
            client.place_order("TICKER", "yes", 0, 50)

    def test_dry_run_order_no_api_call(self):
        """dry_run=True returns preview without making an API call."""
        mock_auth = MagicMock()
        client = KalshiClient(auth=mock_auth)

        result = client.place_order(
            ticker="KXBTC15M-24NOV1913-T10000",
            side="yes",
            count=10,
            price_cents=65,
            dry_run=True,
        )

        assert result["dry_run"] is True
        assert result["ticker"] == "KXBTC15M-24NOV1913-T10000"
        assert result["side"] == "yes"
        assert result["count"] == 10
        assert result["price_cents"] == 65
        assert result["estimated_cost_cents"] == 650
        assert result["max_payout_cents"] == 1000
        # No API call was made
        assert not mock_auth.headers_for.called

    def test_get_markets_makes_get_request(self):
        """get_markets calls the correct endpoint."""
        mock_auth = MagicMock()
        mock_auth.headers_for.return_value = {"Content-Type": "application/json"}

        sample_response = {
            "markets": [
                {
                    "ticker": "KXBTC15M-24NOV1913-T10000",
                    "title": "BTC above $100k",
                    "status": "open",
                    "yes_bid": 45,
                    "yes_ask": 47,
                }
            ],
            "cursor": "",
        }

        with patch("httpx.Client.get") as mock_get:
            mock_get.return_value = make_response(sample_response)
            client = KalshiClient(auth=mock_auth)
            result = client.get_markets(status="open", limit=5)

        assert "markets" in result
        assert len(result["markets"]) == 1
        assert result["markets"][0]["ticker"] == "KXBTC15M-24NOV1913-T10000"

    def test_api_error_raises(self):
        """Non-2xx responses raise KalshiAPIError."""
        mock_auth = MagicMock()
        mock_auth.headers_for.return_value = {"Content-Type": "application/json"}

        with patch("httpx.Client.get") as mock_get:
            mock_get.return_value = make_response(
                {"message": "Not found"}, status_code=404
            )
            client = KalshiClient(auth=mock_auth)
            with pytest.raises(KalshiAPIError) as exc_info:
                client.get_market("NONEXISTENT-TICKER")

        assert exc_info.value.status_code == 404

    def test_context_manager(self):
        """Client works as a context manager."""
        with KalshiClient() as client:
            assert client is not None


# ── Dry-run calculation tests ─────────────────────────────────────────────────


class TestDryRunCalculations:
    """Verify order preview math is correct."""

    def _dry_run(self, side, count, price_cents):
        mock_auth = MagicMock()
        client = KalshiClient(auth=mock_auth)
        return client.place_order("TICKER", side, count, price_cents, dry_run=True)

    def test_cost_calculation(self):
        result = self._dry_run("yes", 5, 60)
        assert result["estimated_cost_cents"] == 300  # 5 * 60
        assert result["estimated_cost_display"] == "$3.00"

    def test_max_payout(self):
        result = self._dry_run("yes", 10, 75)
        assert result["max_payout_cents"] == 1000  # 10 * 100
        assert result["max_payout_display"] == "$10.00"

    def test_no_side_dry_run(self):
        result = self._dry_run("no", 3, 40)
        assert result["side"] == "no"
        assert result["estimated_cost_cents"] == 120


# ── Tier detection ────────────────────────────────────────────────────────────


class TestTierDetection:
    def test_free_tier_when_no_env(self, monkeypatch):
        monkeypatch.delenv("KALSHI_API_KEY", raising=False)
        monkeypatch.delenv("KALSHI_PRIVATE_KEY_PATH", raising=False)
        monkeypatch.delenv("KALSHI_PRIVATE_KEY_PEM", raising=False)

        from kalshi_mcp.server import _tier
        assert _tier() == "free"

    def test_pro_tier_with_env(self, monkeypatch):
        monkeypatch.setenv("KALSHI_API_KEY", "fake-uuid")
        monkeypatch.setenv("KALSHI_PRIVATE_KEY_PATH", "/some/path.pem")

        from kalshi_mcp.server import _tier
        assert _tier() == "pro"
