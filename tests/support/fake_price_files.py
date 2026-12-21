"""The supermarket chains' price sites, faked (qbot#49): Shufersal's public page and its file
store, and the shared price portal with a public user per chain. Each chain's file is gzipped XML
built from the products a test gives."""

import gzip
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from urllib.parse import parse_qs

import httpx

# (code, name, price, weighted)
type Row = tuple[str, str, float, bool]

SHUFERSAL_BLOB = "https://pricesprodpublic.blob.core.windows.net/pricefull"


def price_file(rows: Sequence[Row], store: str = "001") -> bytes:
    items = "".join(
        "<Item>"
        f"<ItemCode>{code}</ItemCode><ItemName>{name}</ItemName>"
        "<ManufactureName>maker</ManufactureName><Quantity>1.00</Quantity>"
        f"<UnitQty>{'קילוגרם' if weighted else 'יחידה'}</UnitQty>"
        f"<bIsWeighted>{int(weighted)}</bIsWeighted><ItemPrice>{price:.2f}</ItemPrice>"
        "</Item>"
        for code, name, price, weighted in rows
    )
    xml = f"\ufeff<Root><StoreID>{store}</StoreID><Items>{items}</Items></Root>"
    return gzip.compress(xml.encode())


@dataclass
class FakePriceSites:
    # Portal user → (store, gzipped file); Shufersal's file.
    portal: dict[str, tuple[str, bytes]] = field(default_factory=dict[str, tuple[str, bytes]])
    shufersal: bytes | None = None
    requests: list[str] = field(default_factory=list[str])
    # A test can send the Shufersal page's link off the list.
    shufersal_link: str | None = None

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self._handle)

    def _handle(self, request: httpx.Request) -> httpx.Response:
        url = request.url
        self.requests.append(f"{request.method} {url.host}{url.path}")
        if url.host == "prices.shufersal.co.il" and url.path == "/FileObject/UpdateCategory":
            if self.shufersal is None:
                return httpx.Response(200, text="<table></table>")
            name = "PriceFull7290027600007-002-413-20261219-034000.gz"
            link = self.shufersal_link or f"{SHUFERSAL_BLOB}/{name}?sv=1&amp;sig=x"
            older = f"{SHUFERSAL_BLOB}/PriceFull7290027600007-002-413-20261218-034000.gz?sv=1"
            rows = [link] if self.shufersal_link else [older, link]
            page = "".join(
                f'<tr><td><a href="{href}">Download</a></td><td>413 - שופרסל ONLINE</td></tr>'
                for href in rows
            )
            return httpx.Response(200, text=page)
        if url.host == "pricesprodpublic.blob.core.windows.net":
            if "20261219" in url.path and self.shufersal is not None:
                return httpx.Response(200, content=self.shufersal)
            return httpx.Response(200, content=price_file([("1", "old", 99.0, False)]))
        if url.host == "url.publishedprices.co.il":
            return self._portal(request)
        return httpx.Response(404)

    def _portal(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        form = {k: v[0] for k, v in parse_qs(request.content.decode()).items()}
        user = request.headers.get("cookie", "").removeprefix("user=")
        if path == "/login" and request.method == "GET":
            return httpx.Response(200, text='<meta name="csrftoken" content="login-csrf">')
        if path == "/login/user" and request.method == "POST":
            if form.get("csrftoken") != "login-csrf" or form.get("username") not in self.portal:
                return httpx.Response(200, text='<meta name="csrftoken" content="login-csrf">')
            return httpx.Response(
                302,
                headers={"location": "/file", "set-cookie": f"user={form['username']}; Path=/"},
            )
        if user not in self.portal:
            return httpx.Response(302, headers={"location": "/login"})
        store, file = self.portal[user]
        if path == "/file":
            return httpx.Response(200, text='<meta name="csrftoken" content="files-csrf">')
        if path == "/file/json/dir" and form.get("csrftoken") == "files-csrf":
            names = [
                (f"PriceFull7290058140886-001-{store}-20261219-080000.gz", len(file)),
                (f"PriceFull7290058140886-001-{store}-20261218-080000.gz", len(file)),
                ("PriceFull7290058140886-001-999-20261219-080000.gz", 10),
                ("Promo7290058140886-001-001-20261219-080000.gz", 10**8),
            ]
            rows = [{"fname": name, "size": size} for name, size in names]
            return httpx.Response(200, text=json.dumps({"aaData": rows}))
        if path == f"/file/d/PriceFull7290058140886-001-{store}-20261219-080000.gz":
            return httpx.Response(200, content=file)
        if path.startswith("/file/d/"):
            return httpx.Response(200, content=price_file([("1", "stale", 1.0, False)]))
        return httpx.Response(404)
