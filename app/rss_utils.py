"""DNS-pinned RSS fetching shared by the site and QuestLog dashboards."""

import ipaddress
import socket
import time
from urllib.parse import urljoin, urlsplit, urlunsplit

import feedparser
import urllib3

RSS_FETCH_TIMEOUT = 30
RSS_MAX_SIZE = 5 * 1024 * 1024
RSS_MAX_REDIRECTS = 5
RSS_MAX_ADDRESSES = 4


def _resolve_rss_target(url, *, max_url_length=500, blocked_address=None):
    """Validate an RSS URL and return public addresses used for the connection."""
    if not url:
        return None, 'URL is required'
    url = str(url).strip()
    if max_url_length is not None and len(url) > max_url_length:
        return None, f'URL too long (max {max_url_length} characters)'
    try:
        parsed = urlsplit(url)
        scheme = parsed.scheme.lower()
        if scheme not in ('http', 'https'):
            return None, 'URL must use HTTP or HTTPS'
        if parsed.username is not None or parsed.password is not None:
            return None, 'Credentials in feed URLs are not allowed'
        hostname = parsed.hostname
        if not hostname:
            return None, 'Invalid URL - no hostname'
        port = parsed.port or (443 if scheme == 'https' else 80)
    except (TypeError, ValueError):
        return None, 'Invalid URL format'

    hostname = hostname.rstrip('.')
    try:
        hostname = hostname.encode('idna').decode('ascii').lower()
    except UnicodeError:
        return None, 'Invalid hostname'
    blocked_suffixes = (
        '.local', '.internal', '.private', '.corp', '.lan',
        '.intranet', '.localdomain',
    )
    if hostname == 'localhost' or hostname.endswith(blocked_suffixes):
        return None, 'Internal domain names are not allowed'

    try:
        answers = socket.getaddrinfo(
            hostname, port, socket.AF_UNSPEC, socket.SOCK_STREAM,
        )
    except OSError:
        return None, 'Hostname could not be resolved'

    public_addresses = []
    for family, _socktype, _proto, _canonname, sockaddr in answers:
        try:
            address = ipaddress.ip_address(str(sockaddr[0]))
        except ValueError:
            return None, 'Hostname resolved to an invalid address'
        if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
            address = address.ipv4_mapped
            family = socket.AF_INET
        if not address.is_global or address.is_multicast or (
            blocked_address is not None and blocked_address(str(address))
        ):
            return None, f'Non-public address not allowed: {address}'
        item = (family, str(address))
        if item not in public_addresses:
            public_addresses.append(item)
    if not public_addresses:
        return None, 'Hostname did not resolve to a public address'
    # Validate the complete DNS answer set, then bound connection attempts.
    ipv4 = [item for item in public_addresses if item[0] == socket.AF_INET]
    ipv6 = [item for item in public_addresses if item[0] == socket.AF_INET6]
    selected_addresses = ipv4[:2] + ipv6[:2]
    for item in public_addresses:
        if item not in selected_addresses and len(selected_addresses) < RSS_MAX_ADDRESSES:
            selected_addresses.append(item)

    host_for_header = f'[{hostname}]' if ':' in hostname else hostname
    default_port = 443 if scheme == 'https' else 80
    host_header = (
        host_for_header
        if port == default_port
        else f'{host_for_header}:{port}'
    )
    normalized_url = urlunsplit((
        scheme, host_header, parsed.path or '/', parsed.query, '',
    ))
    return {
        'url': normalized_url,
        'scheme': scheme,
        'hostname': hostname,
        'port': port,
        'addresses': [address for _family, address in selected_addresses],
        'host_header': host_header,
        'request_target': urlunsplit((
            '', '', parsed.path or '/', parsed.query, '',
        )),
    }, None


def validate_rss_url(url):
    """Return whether the complete current DNS answer set is public."""
    target, error = _resolve_rss_target(url)
    return target is not None, error


def _fetch_target_once(target, timeout, max_size, deadline=None, *, preview=False):
    """Connect only to addresses already returned by the validated lookup."""
    if deadline is None:
        deadline = time.monotonic() + timeout
    for address in target['addresses']:
        pool = None
        response = None
        try:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None, {}, b'', 'Request timed out'
            timeout_config = urllib3.Timeout(total=remaining)
            if target['scheme'] == 'https':
                pool = urllib3.HTTPSConnectionPool(
                    address,
                    port=target['port'],
                    timeout=timeout_config,
                    retries=False,
                    cert_reqs='CERT_REQUIRED',
                    assert_hostname=target['hostname'],
                    server_hostname=target['hostname'],
                )
            else:
                pool = urllib3.HTTPConnectionPool(
                    address,
                    port=target['port'],
                    timeout=timeout_config,
                    retries=False,
                )
            headers = {
                'Host': target['host_header'],
                'User-Agent': 'QuestLog RSS Bot/1.0',
                'Accept': 'application/rss+xml, application/xml, application/atom+xml, text/xml, */*',
                'Accept-Encoding': 'identity',
            }
            if preview:
                headers.update({
                    'User-Agent': 'Mozilla/5.0 (compatible; QuestLogBot/1.0)',
                    'Accept': 'text/html',
                })
            response = pool.urlopen(
                'GET',
                target['request_target'],
                redirect=False,
                preload_content=False,
                headers=headers,
            )
            if preview:
                if (
                    200 <= response.status < 300
                    and 'html' in response.headers.get('Content-Type', '').lower()
                ):
                    return response.status, response.headers, response.read(max_size), None
                return response.status, response.headers, b'', None
            content_length = response.headers.get('Content-Length')
            if content_length:
                try:
                    declared_size = int(content_length)
                except ValueError:
                    return None, {}, b'', 'Invalid Content-Length header'
                if declared_size < 0 or declared_size > max_size:
                    return None, {}, b'', (
                        f'Feed too large (max {max_size // 1024 // 1024}MB)'
                    )
            content = bytearray()
            while True:
                chunk = response.read(8192)
                if not chunk:
                    break
                content.extend(chunk)
                if len(content) > max_size:
                    return None, {}, b'', (
                        f'Feed too large (max {max_size // 1024 // 1024}MB)'
                    )
            return response.status, response.headers, bytes(content), None
        except Exception:
            pass
        finally:
            if response is not None:
                response.release_conn()
            if pool is not None:
                pool.close()
    return None, {}, b'', 'Connection failed'


def secure_fetch_rss(url, timeout=RSS_FETCH_TIMEOUT, max_size=RSS_MAX_SIZE):
    """Fetch an RSS feed without a DNS validation-to-connection gap."""
    target, error = _resolve_rss_target(url)
    if target is None:
        return None, error

    deadline = time.monotonic() + timeout
    for _redirect_count in range(RSS_MAX_REDIRECTS + 1):
        status, headers, content, error = _fetch_target_once(
            target, timeout, max_size, deadline,
        )
        if error:
            return None, error
        if status in (301, 302, 303, 307, 308):
            location = headers.get('Location')
            if not location:
                return None, 'Redirect with no Location header'
            redirect_url = urljoin(target['url'], location)
            target, error = _resolve_rss_target(redirect_url)
            if target is None:
                return None, f'Blocked redirect: {error}'
            continue
        if status != 200:
            return None, f'HTTP error: {status}'

        parsed = feedparser.parse(content)
        if parsed.bozo and not parsed.entries:
            parse_error = str(parsed.get(
                'bozo_exception', 'Unknown parse error',
            ))
            return None, f'Failed to parse feed: {parse_error}'
        return parsed, None

    return None, f'Too many redirects (max {RSS_MAX_REDIRECTS})'
