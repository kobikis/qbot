"""Fetching a chain's latest full price file (qbot#49), on the app's side, only from the hosts in
`qbot.shopping.chains`, never following a redirect off them, with caps on every size.

- **Shufersal** lists its files on a public page; qbot picks the newest `PriceFull` file of its
  online store and downloads it from the address the page gives, if that is on the list.
- **The shared portal** (url.publishedprices.co.il) has a public user per chain with no password.
  qbot signs in as it, lists the chain's `PriceFull` files, and takes the newest file of the
  store with the most items.

Tests hand `PriceFiles` a fake's transport (`tests/support/fake_price_files.py`).
"""

import html
import json
import re
from dataclasses import dataclass
from typing import Any, cast

import httpx

from qbot.shopping.chains import PORTAL, SHUFERSAL, Chain, allowed

TIMEOUT_SECONDS = 120.0
FILE_MAX_BYTES = 40 * 1024 * 1024
PAGE_MAX_BYTES = 5 * 1024 * 1024
REDIRECTS_MAX = 3

_CSRF = re.compile(r'name="csrftoken"\s+content="([^"]{1,200})"')
_SHUFERSAL_LINK = re.compile(r'href="(https://[^"]{1,2000})"')
_SHUFERSAL_ROW = re.compile(r"<td>(\d+)\s*-\s*([^<]{1,120})</td>")
_PORTAL_FILE = re.compile(r"^PriceFull\d{13}-(\d{3})-(\d{1,4})-(\d{8})-(\d{4,6})\.(?:gz|xml)$")


class PriceFileProblem(Exception):
    """The file couldn't be fetched: in words for Settings → Shopping."""


@dataclass(frozen=True)
class PriceFile:
    store: str
    store_name: str
    gzipped: bytes


@dataclass(frozen=True)
class Fetched:
    url: str
    body: bytes

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> Any:
        return json.loads(self.body)


class PriceFiles:
    def __init__(self, transport: httpx.AsyncBaseTransport | None = None) -> None:
        self._transport = transport

    def _client(self) -> httpx.AsyncClient:
        # A client of its own per fetch: the portal's sign-in is a cookie for that chain only.
        return httpx.AsyncClient(
            transport=self._transport,
            timeout=TIMEOUT_SECONDS,
            follow_redirects=False,
            headers={"user-agent": "qbot"},
        )

    async def latest(self, chain: Chain) -> PriceFile:
        try:
            async with self._client() as client:
                if chain.source == "shufersal":
                    return await _shufersal(client, chain)
                return await _portal(client, chain)
        except httpx.HTTPError:
            raise PriceFileProblem(f"{chain.name}'s price site didn't answer.") from None


async def _get(
    client: httpx.AsyncClient, url: str, limit: int, data: dict[str, str] | None = None
) -> Fetched:
    """A GET (or a form POST) on the list, following at most a few redirects that stay on it."""
    for _ in range(REDIRECTS_MAX + 1):
        if not allowed(url):
            raise PriceFileProblem("A price site sent qbot to an address off its list.")
        request = client.build_request("POST" if data is not None else "GET", url, data=data)
        response = await client.send(request, stream=True)
        try:
            if response.is_redirect and "location" in response.headers:
                url = str(response.url.join(response.headers["location"]))
                data = None
                continue
            if response.status_code != 200:
                raise PriceFileProblem(f"A price site answered {response.status_code}.")
            body = bytearray()
            async for chunk in response.aiter_bytes():
                body += chunk
                if len(body) > limit:
                    raise PriceFileProblem("A price file was larger than qbot reads.")
            return Fetched(url=str(response.url), body=bytes(body))
        finally:
            await response.aclose()
    raise PriceFileProblem("A price site redirected too many times.")


async def _shufersal(client: httpx.AsyncClient, chain: Chain) -> PriceFile:
    page = await _get(
        client,
        f"{SHUFERSAL}/FileObject/UpdateCategory?catID=2&storeId={chain.account}&page=1",
        PAGE_MAX_BYTES,
    )
    text = page.text
    links = [html.unescape(link) for link in _SHUFERSAL_LINK.findall(text)]
    files = [link for link in links if "/pricefull/" in link.lower() and allowed(link)]
    if not files:
        raise PriceFileProblem("Shufersal's page lists no price file for its online store.")
    newest = max(files, key=lambda link: link.split("?")[0])
    row = _SHUFERSAL_ROW.search(text)
    name = html.unescape(row.group(2)).strip() if row else f"Store {chain.account}"
    file = await _get(client, newest, FILE_MAX_BYTES)
    return PriceFile(store=chain.account, store_name=name, gzipped=file.body)


def _csrf(text: str) -> str:
    found = _CSRF.search(text)
    if found is None:
        raise PriceFileProblem("The price portal's page changed: qbot can't sign in.")
    return found.group(1)


async def _portal(client: httpx.AsyncClient, chain: Chain) -> PriceFile:
    login = await _get(client, f"{PORTAL}/login", PAGE_MAX_BYTES)
    files_page = await _get(
        client,
        f"{PORTAL}/login/user",
        PAGE_MAX_BYTES,
        data={"username": chain.account, "password": "", "csrftoken": _csrf(login.text)},
    )
    if not str(files_page.url).startswith(f"{PORTAL}/file"):
        raise PriceFileProblem(f"The price portal didn't let qbot in as {chain.name}.")
    listing = await _get(
        client,
        f"{PORTAL}/file/json/dir",
        PAGE_MAX_BYTES,
        data={
            "sSearch": "PriceFull",
            "iDisplayLength": "100000",
            "csrftoken": _csrf(files_page.text),
        },
    )
    try:
        rows = cast(dict[str, Any], listing.json()).get("aaData")
    except ValueError, AttributeError:
        rows = None
    newest: dict[str, tuple[str, str, int]] = {}
    for row in cast(list[Any], rows) if isinstance(rows, list) else []:
        entry = cast(dict[str, Any], row) if isinstance(row, dict) else {}
        name, size = entry.get("fname"), entry.get("size")
        match = _PORTAL_FILE.match(name) if isinstance(name, str) else None
        if match is None or not isinstance(size, int) or isinstance(size, bool):
            continue
        store, stamp = match.group(2), match.group(3) + match.group(4)
        if store not in newest or stamp > newest[store][0]:
            newest[store] = (stamp, cast(str, name), size)
    if not newest:
        raise PriceFileProblem(f"The price portal lists no price file for {chain.name}.")
    store, (_, name, _) = max(newest.items(), key=lambda kv: kv[1][2])
    file = await _get(client, f"{PORTAL}/file/d/{name}", FILE_MAX_BYTES)
    return PriceFile(store=store, store_name=f"Store {store}", gzipped=file.body)
