"""Who hosts a domain's mail: its MX records, by plain DNS from the hub. Nothing is sent to an
outside service; the browser maps the host names to a provider."""

import dns.asyncresolver
import dns.exception

DNS_SECONDS = 3.0


async def mx_hosts(domain: str) -> list[str]:
    try:
        answer = await dns.asyncresolver.resolve(domain, "MX", lifetime=DNS_SECONDS)
    except (dns.exception.DNSException, OSError):
        return []
    ranked = sorted(answer, key=lambda record: record.preference)
    return [str(record.exchange).rstrip(".").lower() for record in ranked][:5]
