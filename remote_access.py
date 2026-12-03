#!/usr/bin/env python3
"""
Read-Only Tailscale Remote-Access Health Monitor for /api/status.

Queries `tailscale status --json` with a short timeout and caches the result
for 30 seconds. Designed to NEVER block the Flask thread or raise an exception
if Tailscale is missing, stopped, timed out, or unauthenticated.
"""

from __future__ import annotations

import json
import subprocess
import threading
import time
from typing import Any, Callable, Dict, List, Optional

ZERO_HANDSHAKE_PREFIX = "0001-01-01"


def _pick_ipv4(ips: Any) -> Optional[str]:
    if not isinstance(ips, list):
        return None
    str_ips = [str(ip).strip() for ip in ips if isinstance(ip, str) and ip.strip()]
    for ip in str_ips:
        if "." in ip and ":" not in ip:
            return ip
    return str_ips[0] if str_ips else None


def _extract_latest_handshake(payload: Dict[str, Any]) -> Optional[str]:
    peers = payload.get("Peer")
    if not isinstance(peers, dict):
        return None
    timestamps: List[str] = []
    for peer in peers.values():
        if not isinstance(peer, dict):
            continue
        hs = peer.get("LastHandshake")
        if isinstance(hs, str):
            hs_s = hs.strip()
            if hs_s and not hs_s.startswith(ZERO_HANDSHAKE_PREFIX):
                timestamps.append(hs_s)
    return max(timestamps) if timestamps else None


def parse_tailscale_status_json(raw_json: str) -> Dict[str, Any]:
    """Parse stdout of `tailscale status --json` into a compact status dictionary."""
    data = json.loads(raw_json)
    if not isinstance(data, dict):
        raise ValueError("tailscale status JSON root is not an object")

    backend_state = str(data.get("BackendState") or "Unknown")
    self_info = data.get("Self") if isinstance(data.get("Self"), dict) else {}

    ts_ip = _pick_ipv4(data.get("TailscaleIPs")) or _pick_ipv4(self_info.get("TailscaleIPs"))
    dns_raw = self_info.get("DNSName")
    dns_name = str(dns_raw).rstrip(".") if isinstance(dns_raw, str) and dns_raw.strip() else None
    last_handshake = _extract_latest_handshake(data)

    return {
        "tailscale_installed": True,
        "backend_state": backend_state,
        "tailscale_ip": ts_ip,
        "dns_name": dns_name,
        "last_handshake": last_handshake,
    }


class RemoteAccessMonitor:
    """Thread-safe, 30s-cached, never-raising reader for Tailscale status."""

    def __init__(
        self,
        cache_ttl_s: float = 30.0,
        timeout_s: float = 2.0,
        runner: Callable[..., Any] = subprocess.run,
        time_fn: Callable[[], float] = time.monotonic,
    ) -> None:
        self.cache_ttl_s = max(0.0, float(cache_ttl_s))
        self.timeout_s = max(0.1, float(timeout_s))
        self._runner = runner
        self._time = time_fn
        self._lock = threading.Lock()
        self._cached: Optional[Dict[str, Any]] = None
        self._cached_at: float = 0.0

    def _query_once(self) -> Dict[str, Any]:
        try:
            proc = self._runner(
                ["tailscale", "status", "--json"],
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                check=False,
            )
        except FileNotFoundError:
            return {
                "tailscale_installed": False,
                "backend_state": "NotInstalled",
                "tailscale_ip": None,
                "dns_name": None,
                "last_handshake": None,
            }
        except subprocess.TimeoutExpired:
            return {
                "tailscale_installed": True,
                "backend_state": "Timeout",
                "tailscale_ip": None,
                "dns_name": None,
                "last_handshake": None,
            }
        except Exception:
            return {
                "tailscale_installed": False,
                "backend_state": "Unavailable",
                "tailscale_ip": None,
                "dns_name": None,
                "last_handshake": None,
            }

        stdout = getattr(proc, "stdout", "") or ""
        if stdout.strip():
            try:
                return parse_tailscale_status_json(stdout)
            except Exception:
                pass

        return {
            "tailscale_installed": True,
            "backend_state": "Stopped" if getattr(proc, "returncode", 1) != 0 else "Unknown",
            "tailscale_ip": None,
            "dns_name": None,
            "last_handshake": None,
        }

    def get_status(self, force_refresh: bool = False) -> Dict[str, Any]:
        now = self._time()
        with self._lock:
            if (
                not force_refresh
                and self._cached is not None
                and (now - self._cached_at) < self.cache_ttl_s
            ):
                return dict(self._cached)

            status = self._query_once()
            self._cached = status
            self._cached_at = now
            return dict(status)
