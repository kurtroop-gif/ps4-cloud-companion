from ipaddress import IPv4Address, IPv4Network
from urllib.parse import urlsplit

LAN_NETWORKS = tuple(map(IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))


def is_lan_ip(value):
    try:
        ip = IPv4Address(value)
    except ValueError:
        return False
    return any(ip in network for network in LAN_NETWORKS)


def dashboard_origin(url):
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError:
        return None
    if (not parsed.hostname or parsed.username or parsed.password or parsed.path
            or parsed.query or parsed.fragment or port == 0
            or any(character.isspace() or character == "\\" for character in url)):
        return None
    if parsed.scheme == "https":
        return url
    if parsed.scheme != "http":
        return None
    if parsed.hostname in {"localhost", "127.0.0.1", "::1"}:
        return url
    return url if is_lan_ip(parsed.hostname) else None
