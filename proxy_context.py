"""Use a forwarded client IP only from explicitly trusted socket peers.

The hosted example overwrites X-Real-IP at its one trusted edge proxy. This
module does not interpret X-Forwarded-For, Forwarded, CDN chains or hostnames.
"""
import ipaddress
import os
from functools import lru_cache


@lru_cache(maxsize=8)
def _configuration(value):
    if not value.strip():
        return (), ()
    if len(value) > 8192:
        return (), ('TRUSTED_PROXY_CIDRS is too long.',)
    entries = [part.strip() for part in value.split(',')]
    if len(entries) > 32 or any(not entry for entry in entries):
        return (), ('TRUSTED_PROXY_CIDRS must contain 1–32 explicit addresses or CIDRs.',)
    networks = []
    try:
        for entry in entries:
            network = ipaddress.ip_network(entry, strict=True)
            if network.prefixlen == 0:
                return (), ('TRUSTED_PROXY_CIDRS cannot trust every address.',)
            networks.append(network)
    except ValueError:
        return (), ('TRUSTED_PROXY_CIDRS contains an invalid address or network.',)
    return tuple(networks), ()


def valid_config():
    """Fixed strings only; malformed configuration disables all proxy trust."""
    return list(_configuration(os.getenv('TRUSTED_PROXY_CIDRS', ''))[1])


def _address(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 64 or '%' in value:
        raise ValueError('Invalid numeric IP')
    value = value.strip()
    address = ipaddress.ip_address(value)
    return address.ipv4_mapped if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped else address


def client_ip(peer, headers):
    """Return a canonical IP suitable for a rate-limit key; fail back to peer.

    Duplicate X-Real-IP fields, lists, ports, DNS names and malformed values are
    ignored. No error message contains a header or the configured proxy values.
    """
    try:
        peer_address = _address(peer)
    except (ValueError, TypeError):
        return 'unknown-peer'
    fallback = str(peer_address)
    networks, errors = _configuration(os.getenv('TRUSTED_PROXY_CIDRS', ''))
    if errors or not any(peer_address.version == network.version and peer_address in network for network in networks):
        return fallback
    try:
        if hasattr(headers, 'get_all'):
            values = headers.get_all('X-Real-IP', [])
            if len(values) != 1:
                return fallback
            value = values[0]
        else:
            value = headers.get('X-Real-IP', '')
        actual = _address(value)
        if actual.is_unspecified or actual.is_multicast:
            return fallback
        return str(actual)
    except (ValueError, TypeError, AttributeError):
        return fallback
