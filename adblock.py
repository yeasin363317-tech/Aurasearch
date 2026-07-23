"""
adblock.py
-----------
Lightweight ad/tracker blocklist for AuraSearch.

`AD_DOMAINS` is a curated list of well-known ad-serving and tracking
domains (ad networks, analytics pixels, DSPs, etc). It is checked before
any outbound fetch, both on the backend (crawler.py) and mirrored to the
frontend for the "adblocker" toggle in the browser UI.

Note: this is a hand-curated list of real, verifiable domains rather than
a full EasyList dump (EasyList itself has 100k+ rules and needs to be
downloaded from https://easylist.to -- this repo has no internet access
baked in, so we ship a solid, genuinely-blocking starter list instead and
you can extend it by appending to AD_DOMAINS or wiring in a real EasyList
file at startup).
"""

import re
from urllib.parse import urlparse

AD_DOMAINS: set[str] = {
    # Google / DoubleClick ad stack
    "doubleclick.net", "googlesyndication.com", "googleadservices.com",
    "google-analytics.com", "googletagmanager.com", "googletagservices.com",
    "adservice.google.com", "pagead2.googlesyndication.com", "admob.com",
    "2mdn.net", "googleadsserving.cn",

    # Facebook / Meta
    "facebook.net", "connect.facebook.net", "an.facebook.com",
    "atdmt.com", "fbcdn.net",

    # Amazon ads
    "amazon-adsystem.com", "assoc-amazon.com",

    # Microsoft / Bing ads
    "ads.microsoft.com", "bat.bing.com", "clarity.ms",

    # Major ad networks / exchanges / DSPs
    "adnxs.com", "adroll.com", "criteo.com", "criteo.net", "rubiconproject.com",
    "openx.net", "pubmatic.com", "taboola.com", "outbrain.com", "revcontent.com",
    "mgid.com", "media.net", "sharethrough.com", "smartadserver.com",
    "adform.net", "yieldmo.com", "indexexchange.com", "casalemedia.com",
    "contextweb.com", "spotxchange.com", "innovid.com", "tremorhub.com",
    "advertising.com", "adcolony.com", "applovin.com", "chartboost.com",
    "vungle.com", "unityads.unity3d.com", "inmobi.com", "smaato.net",
    "yieldlab.net", "adition.com", "improvedigital.com", "triplelift.com",
    "gumgum.com", "sovrn.com", "lijit.com", "33across.com", "bidswitch.net",
    "districtm.io", "sonobi.com", "aniview.com", "teads.tv",

    # Analytics / tracking / telemetry
    "scorecardresearch.com", "quantserve.com", "quantcount.com", "hotjar.com",
    "mixpanel.com", "segment.com", "segment.io", "amplitude.com",
    "fullstory.com", "mouseflow.com", "crazyegg.com", "chartbeat.com",
    "newrelic.com", "nr-data.net", "optimizely.com", "cxense.com",
    "krxd.net", "bluekai.com", "exelator.com", "adsrvr.org", "turn.com",
    "eyeota.net", "demdex.net", "everesttech.net", "rlcdn.com",
    "mathtag.com", "tapad.com", "agkn.com", "flashtalking.com",

    # Popunder / redirect / malvertising-adjacent networks
    "propellerads.com", "popads.net", "popcash.net", "adcash.com",
    "exoclick.com", "juicyads.com", "trafficjunky.com", "clickadu.com",
    "hilltopads.net", "adsterra.com", "zeropark.com", "revenuehits.com",
    "adspyglass.com", "adprofit.co", "adexc.co",

    # Misc widely-blocked ad/tracking infra
    "yahoo-adssettings.yahoo.com", "advertising.yieldmanager.com",
    "serving-sys.com", "adsafeprotected.com", "moatads.com",
    "doubleverify.com", "zedo.com", "adzerk.net", "loopme.com",
    "smartyads.com", "onetag-sys.com", "kargo.com", "undertone.com",
    "adyoulike.com", "ligatus.com", "plista.com", "nativo.com",
    "content.ad", "adblade.com", "adk2.com", "traffichaus.com",
    "exponential.com", "ybrant.com", "adhigh.net", "propellerclick.com",
}


def _domain_of(url: str) -> str:
    """Extract a bare, lowercase domain (no port, no 'www.') from a URL."""
    netloc = urlparse(url).netloc.lower()
    netloc = netloc.split(":")[0]
    if netloc.startswith("www."):
        netloc = netloc[4:]
    return netloc


def is_ad_domain(url: str) -> bool:
    """Return True if the URL's domain is a known ad/tracker domain.

    Matches exact domains or any subdomain of a blocked entry, so e.g.
    'pixel.doubleclick.net' is caught by the 'doubleclick.net' entry.
    """
    domain = _domain_of(url)
    return any(domain == d or domain.endswith("." + d) for d in AD_DOMAINS)


def domain_list() -> list[str]:
    """Return the full blocklist, sorted, for exposing to the frontend."""
    return sorted(AD_DOMAINS)
