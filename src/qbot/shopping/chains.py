"""The supermarket chains whose public price files qbot reads (qbot#49), and the only hosts it
fetches them from. Israel's price-transparency rule has each chain publish its full price list
every day; the list here is fixed in code, so a file is never fetched from an address the model,
a page or a file gave, only from these hosts, over https."""

from dataclasses import dataclass
from typing import Literal
from urllib.parse import urlsplit

SHUFERSAL = "https://prices.shufersal.co.il"
SHUFERSAL_FILES = "pricesprodpublic.blob.core.windows.net"
PORTAL = "https://url.publishedprices.co.il"

HOSTS = frozenset({"prices.shufersal.co.il", SHUFERSAL_FILES, "url.publishedprices.co.il"})


@dataclass(frozen=True)
class Chain:
    id: str
    name: str
    source: Literal["shufersal", "portal"]
    # The portal's public user for the chain (no password), or Shufersal's store number.
    account: str


CHAINS = (
    Chain("shufersal", "Shufersal", "shufersal", "413"),
    Chain("rami-levy", "Rami Levy", "portal", "RamiLevi"),
    Chain("osher-ad", "Osher Ad", "portal", "osherad"),
    Chain("yohananof", "Yohananof", "portal", "yohananof"),
    Chain("tiv-taam", "Tiv Taam", "portal", "TivTaam"),
    Chain("keshet", "Keshet Teamim", "portal", "Keshet"),
    Chain("dor-alon", "Dor Alon", "portal", "doralon"),
    Chain("fresh-market", "Fresh Market", "portal", "freshmarket"),
    Chain("salach-dabach", "Salach Dabach", "portal", "SalachD"),
)
BY_ID = {chain.id: chain for chain in CHAINS}


def allowed(url: str) -> bool:
    """An https address on one of the price hosts, with no user, password or odd port."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme == "https"
        and parts.hostname in HOSTS
        and port in (None, 443)
        and parts.username is None
        and parts.password is None
    )
