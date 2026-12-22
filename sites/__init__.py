"""Site registry: maps a URL to its SiteProfile. Site selection is purely by
URL (the two platforms' markup never coexists), same as before -- only now the
per-site details live in one file each rather than in comma-joined selectors."""
from urllib.parse import urlsplit

from .base import SiteProfile
from . import (cricmatch, spin24star, khelofun, starexch, winclash,
               khelstake, funcrash, playcric365, playkaro365)

# Register each site here. To add one: create sites/<site>.py with a PROFILE and
# append it below.
PROFILES = [cricmatch.PROFILE, spin24star.PROFILE, khelofun.PROFILE,
            starexch.PROFILE, winclash.PROFILE, khelstake.PROFILE,
            funcrash.PROFILE, playcric365.PROFILE,
            playkaro365.PROFILE]

# Used when a URL matches nothing (None, about:blank before navigation, a WAF
# challenge host, etc.) so no engine call site can crash on selector lookup.
DEFAULT_PROFILE = cricmatch.PROFILE


def profile_for(url):
    """Return the SiteProfile whose hostnames match `url`'s host, else the
    default. Substring match (so a btag/query or subdomain still resolves)."""
    try:
        host = (urlsplit(url or "").hostname or "").lower()
    except Exception:
        host = ""
    if host:
        for prof in PROFILES:
            if any(h in host for h in prof.hostnames):
                return prof
    return DEFAULT_PROFILE


def canonical_url(url):
    """`url` with a redirect-only alias host swapped for the site's real host
    (profile.host_aliases), keeping scheme, port, path and query -- so the
    btag survives. Any other URL comes back unchanged."""
    if not url:
        return url
    try:
        parts = urlsplit(url)
        host = (parts.hostname or "").lower()
    except Exception:
        return url
    real = profile_for(url).host_aliases.get(host.removeprefix("www."))
    if not real:
        return url
    netloc = real + (f":{parts.port}" if parts.port else "")
    return parts._replace(netloc=netloc).geturl()


__all__ = ["SiteProfile", "PROFILES", "DEFAULT_PROFILE", "profile_for",
           "canonical_url"]
