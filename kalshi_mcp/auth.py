"""
Kalshi API Authentication
==========================

RSA-PSS signature auth for Kalshi Trade API v2.

Auth scheme:
  KALSHI-ACCESS-KEY       = api_key UUID
  KALSHI-ACCESS-SIGNATURE = base64(RSA-PSS(SHA-256, salt_length=32) of
                             f"{timestamp_s}{METHOD}{full_path}")
  KALSHI-ACCESS-TIMESTAMP = unix timestamp in seconds (string)

where full_path includes the /trade-api/v2 prefix.
"""

from __future__ import annotations

import base64
import time
from pathlib import Path
from typing import Dict, Optional

API_PATH_PREFIX = "/trade-api/v2"


class KalshiAuth:
    """RSA-PSS authenticator for Kalshi API v2."""

    def __init__(
        self,
        api_key: str,
        private_key_path: Optional[str] = None,
        private_key_pem: Optional[str] = None,
    ) -> None:
        """
        Initialize authenticator with API key and private key.

        Args:
            api_key: Kalshi API key UUID
            private_key_path: Path to PEM-encoded RSA private key file
            private_key_pem: PEM-encoded RSA private key as string (alternative to path)

        Raises:
            ValueError: if neither private_key_path nor private_key_pem provided
            FileNotFoundError: if private_key_path does not exist
        """
        if not api_key:
            raise ValueError("api_key is required")
        if not private_key_path and not private_key_pem:
            raise ValueError("Either private_key_path or private_key_pem is required")

        self.api_key = api_key
        self._private_key = self._load_key(private_key_path, private_key_pem)

    # ── Key loading ──────────────────────────────────────────────────────────

    @staticmethod
    def _load_key(path: Optional[str], pem: Optional[str]):
        """Load RSA private key from file or PEM string."""
        try:
            from cryptography.hazmat.primitives.serialization import load_pem_private_key
        except ImportError as exc:
            raise ImportError(
                "cryptography package is required. Install: pip install cryptography"
            ) from exc

        if pem:
            raw = pem.encode() if isinstance(pem, str) else pem
        else:
            key_path = Path(path).expanduser()
            if not key_path.exists():
                raise FileNotFoundError(
                    f"Kalshi private key not found: {key_path}\n"
                    "Generate one at: https://kalshi.com/account/settings"
                )
            raw = key_path.read_bytes()

        try:
            return load_pem_private_key(raw, password=None)
        except Exception as exc:
            raise ValueError(f"Failed to parse RSA private key: {exc}") from exc

    # ── Signing ──────────────────────────────────────────────────────────────

    def _sign(self, method: str, endpoint: str) -> Dict[str, str]:
        """
        Build signed auth headers for a request.

        Args:
            method: HTTP method ("GET", "POST", "DELETE")
            endpoint: endpoint path WITHOUT /trade-api/v2 prefix (e.g. "/markets")

        Returns:
            Dict of auth headers ready to merge into the request
        """
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import padding

        ts = str(int(time.time()))
        full_path = (
            endpoint if endpoint.startswith(API_PATH_PREFIX)
            else f"{API_PATH_PREFIX}{endpoint}"
        )
        message = f"{ts}{method.upper()}{full_path}".encode("utf-8")

        signature = self._private_key.sign(
            message,
            padding.PSS(mgf=padding.MGF1(hashes.SHA256()), salt_length=32),
            hashes.SHA256(),
        )

        return {
            "Content-Type": "application/json",
            "KALSHI-ACCESS-KEY": self.api_key,
            "KALSHI-ACCESS-SIGNATURE": base64.b64encode(signature).decode("utf-8"),
            "KALSHI-ACCESS-TIMESTAMP": ts,
        }

    def headers_for(self, method: str, endpoint: str) -> Dict[str, str]:
        """Public alias for _sign — returns auth headers for the given request."""
        return self._sign(method, endpoint)
