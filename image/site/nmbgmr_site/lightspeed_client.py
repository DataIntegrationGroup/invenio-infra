"""Lightspeed Retail (R-Series) API client: register publications as bookstore items.

No Flask or Invenio imports, so it can be tested on its own (tests/test_lightspeed_client.py).
The admin pages that use it are in lightspeed.py.

API: https://developers.lightspeedhq.com/retail/  (R-Series, API V3)
  token    POST https://cloud.lightspeedapp.com/auth/oauth/token     (form-encoded)
  account  GET  {api}/Account.json
  items    GET  {api}/Account/{accountID}/Item.json?customSku=...
           POST {api}/Account/{accountID}/Item.json                    (JSON body)

Access tokens last about an hour. Refreshing may return a new refresh token that replaces the
old one (single use), so every refresh token the server returns is handed to ``token_store``
before the access token is used; losing it means reconnecting from the admin page.
"""

import time
from decimal import Decimal, InvalidOperation

DEFAULT_TOKEN_URL = "https://cloud.lightspeedapp.com/auth/oauth/token"
DEFAULT_AUTHORIZE_URL = "https://cloud.lightspeedapp.com/auth/oauth/authorize"
DEFAULT_API_URL = "https://api.lightspeedapp.com/API/V3"
DEFAULT_SCOPE = "employee:inventory"

# SKU prefix per series: the same abbreviations as the Bureau's DOIs (10.58799/OFR-652).
SKU_PREFIX = {
    "Open-file Report": "OFR",
    "Bulletin": "B",
    "Circular": "C",
    "Memoir": "M",
    "Open-file Geologic Map": "OF-GM",
    "Geologic Map": "GM",
}

# One Lightspeed item per format a publication is sold in. Overridden by
# NMBGMR_LIGHTSPEED_FORMATS in invenio.cfg.
DEFAULT_FORMATS = [
    {"key": "paper", "label": "Paper copy", "sku_suffix": ""},
    {"key": "cd", "label": "CD/DVD", "sku_suffix": "-CD"},
]

DESCRIPTION_MAX = 255  # Item.description


class LightspeedError(Exception):
    """A failed Lightspeed call; ``status`` is the HTTP status to show (502 for upstream)."""

    def __init__(self, message, status=502):
        super().__init__(message)
        self.status = status


class NotConnected(LightspeedError):
    """No usable refresh token: an administrator has to connect the account (again)."""

    def __init__(self, message="Lightspeed is not connected"):
        super().__init__(message, 409)


# ---------------------------------------------------------------------------- pure helpers


def base_sku(series, number):
    """``OF-GM-318`` from ("Open-file Geologic Map", "318"); None if the series has no prefix."""
    prefix = SKU_PREFIX.get(series or "")
    number = (number or "").strip().upper().replace(" ", "")
    if not prefix or not number:
        return None
    return f"{prefix}-{number}"


def suggested_items(series, number, formats=None):
    """One suggestion per format: [{key, label, sku}], sku None if it can't be derived."""
    base = base_sku(series, number)
    return [
        {"key": f["key"], "label": f["label"], "sku": f"{base}{f.get('sku_suffix', '')}" if base else None}
        for f in (formats or DEFAULT_FORMATS)
    ]


def normalize_price(raw):
    """'12' / '12.5' / '$12.50' -> '12.50'; '' / None -> None. ValueError if not a price."""
    raw = (raw or "").strip().lstrip("$").replace(",", "")
    if not raw:
        return None
    try:
        value = Decimal(raw)
    except InvalidOperation:
        raise ValueError(f"not a price: {raw!r}")
    if value < 0 or value != value.quantize(Decimal("0.01")):
        raise ValueError(f"not a price: {raw!r}")
    return f"{value:.2f}"


def item_description(series, number, title, format_label=None, first_format=True):
    """'OF-GM 318: Geologic map of ...' plus ' (CD/DVD)' for formats after the first."""
    prefix = SKU_PREFIX.get(series or "")
    head = f"{prefix} {number}: " if prefix and number else ""
    tail = f" ({format_label})" if format_label and not first_format else ""
    text = " ".join(f"{head}{title or ''}".split())
    room = DESCRIPTION_MAX - len(tail)
    if len(text) > room:
        text = text[: room - 1].rstrip() + "…"
    return text + tail


def item_payload(description, sku, price=None, category_id=None):
    """Body for POST Item.json. No price: the bookstore sets it in Lightspeed."""
    body = {"description": description, "customSku": sku, "itemType": "default"}
    if category_id:
        body["categoryID"] = str(category_id)
    if price is not None:
        body["Prices"] = {"ItemPrice": [{"amount": price, "useType": "Default"}]}
    return body


def _as_list(value):
    """Lightspeed returns one result as an object and several as a list."""
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


# ---------------------------------------------------------------------------- client


class MemoryTokenStore:
    """Token store for tests and local development (lost on restart)."""

    def __init__(self, refresh_token=None):
        self.refresh_token = refresh_token

    def get_refresh_token(self):
        return self.refresh_token

    def set_refresh_token(self, token):
        self.refresh_token = token


class LightspeedClient:
    """Talks to one Lightspeed account.

    token_store: has get_refresh_token() and set_refresh_token(token).
    session: a requests.Session-like object (tests pass a fake).
    access_cache: dict-like with get/set(key, value, timeout) for the access token across
        processes (Flask-Caching); None keeps it on the instance.
    """

    ACCESS_KEY = "nmbgmr:lightspeed:access"
    LOCK_KEY = "nmbgmr:lightspeed:refreshing"

    def __init__(self, client_id, client_secret, token_store, session=None, account_id=None,
                 api_url=DEFAULT_API_URL, token_url=DEFAULT_TOKEN_URL, access_cache=None,
                 timeout=30, sleep=time.sleep):
        if session is None:
            import requests  # noqa: PLC0415 (only when used for real)

            session = requests.Session()
        self.client_id = client_id
        self.client_secret = client_secret
        self.store = token_store
        self.session = session
        self.account_id = str(account_id) if account_id else None
        self.api_url = api_url.rstrip("/")
        self.token_url = token_url
        self.access_cache = access_cache
        self.timeout = timeout
        self.sleep = sleep
        self._access = None  # (token, expires_at) when there's no access_cache

    # -- tokens

    def _token_request(self, data):
        r = self.session.post(self.token_url, timeout=self.timeout, data={
            "client_id": self.client_id, "client_secret": self.client_secret, **data})
        try:
            body = r.json()
        except ValueError:
            body = {}
        if r.status_code >= 400 or "access_token" not in body:
            detail = body.get("error_description") or body.get("error") or r.status_code
            if data.get("grant_type") == "refresh_token" and r.status_code in (400, 401):
                raise NotConnected(f"Lightspeed refused the saved authorization ({detail}); reconnect")
            raise LightspeedError(f"Lightspeed token request failed ({detail})")
        if body.get("refresh_token"):
            # Save before anything else: the old refresh token may already be spent.
            self.store.set_refresh_token(body["refresh_token"])
        token = body["access_token"]
        ttl = max(60, int(body.get("expires_in") or 3600) - 120)
        if self.access_cache is not None:
            self.access_cache.set(self.ACCESS_KEY, token, timeout=ttl)
        else:
            self._access = (token, time.time() + ttl)
        return token

    def exchange_code(self, code, redirect_uri=None):
        """Finish the "Connect" flow: authorization code -> tokens (refresh token stored)."""
        data = {"grant_type": "authorization_code", "code": code}
        if redirect_uri:
            data["redirect_uri"] = redirect_uri
        return self._token_request(data)

    def access_token(self, force=False):
        if not force:
            if self.access_cache is not None:
                cached = self.access_cache.get(self.ACCESS_KEY)
                if cached:
                    return cached
            elif self._access and time.time() < self._access[1]:
                return self._access[0]
        # Refresh tokens may be single use: with several processes (UI pods, workers), only
        # one refreshes; the others wait for the access token it shares through the cache.
        lock = self.access_cache is not None and hasattr(self.access_cache, "add")
        if lock and not self.access_cache.add(self.LOCK_KEY, 1, timeout=30):
            for _ in range(20):
                self.sleep(0.5)
                cached = self.access_cache.get(self.ACCESS_KEY)
                if cached:
                    return cached
            raise LightspeedError("timed out waiting for another process to refresh the Lightspeed token", 503)
        try:
            refresh = self.store.get_refresh_token()
            if not refresh:
                raise NotConnected()
            return self._token_request({"grant_type": "refresh_token", "refresh_token": refresh})
        finally:
            if lock:
                self.access_cache.delete(self.LOCK_KEY)

    def forget_access_token(self):
        if self.access_cache is not None:
            self.access_cache.delete(self.ACCESS_KEY)
        self._access = None

    # -- requests

    def _request(self, method, path, params=None, json=None):
        url = f"{self.api_url}/{path.lstrip('/')}"
        retried_auth = retried_rate = False
        while True:
            r = self.session.request(method, url, params=params, json=json, timeout=self.timeout,
                                     headers={"Authorization": f"Bearer {self.access_token()}",
                                              "Accept": "application/json"})
            if r.status_code == 401 and not retried_auth:
                retried_auth = True  # expired early or revoked: one fresh token, then give up
                self.forget_access_token()
                continue
            if r.status_code == 429 and not retried_rate:
                retried_rate = True  # leaky-bucket rate limit
                try:
                    wait = float(r.headers.get("Retry-After") or 2)
                except ValueError:
                    wait = 2.0
                self.sleep(min(wait, 30))
                continue
            break
        if r.status_code >= 400:
            try:
                message = r.json().get("message") or r.text
            except ValueError:
                message = r.text
            raise LightspeedError(f"Lightspeed {method} {path}: {r.status_code} {str(message)[:300]}")
        try:
            return r.json()
        except ValueError:
            raise LightspeedError(f"Lightspeed {method} {path}: not JSON")

    def get_account_id(self):
        if not self.account_id:
            accounts = _as_list(self._request("GET", "Account.json").get("Account"))
            if len(accounts) != 1:
                raise LightspeedError(
                    f"{len(accounts)} Lightspeed accounts for this login; set NMBGMR_LIGHTSPEED_ACCOUNT_ID", 409)
            self.account_id = str(accounts[0]["accountID"])
        return self.account_id

    def find_items_by_sku(self, sku):
        data = self._request("GET", f"Account/{self.get_account_id()}/Item.json",
                             params={"customSku": sku})
        return _as_list(data.get("Item"))

    def create_item(self, payload):
        data = self._request("POST", f"Account/{self.get_account_id()}/Item.json", json=payload)
        item = data.get("Item")
        if not isinstance(item, dict) or not item.get("itemID"):
            raise LightspeedError("Lightspeed created no item (no itemID in the response)")
        return item

    def register(self, payload):
        """Create the item unless one with this customSku exists. -> (item, created)."""
        existing = self.find_items_by_sku(payload["customSku"])
        if len(existing) > 1:
            ids = ", ".join(str(i.get("itemID")) for i in existing)
            raise LightspeedError(f"SKU {payload['customSku']} is on several Lightspeed items ({ids}); fix it there", 409)
        if existing:
            return existing[0], False
        return self.create_item(payload), True


class DemoLightspeedClient(LightspeedClient):
    """Demo mode (NMBGMR_LIGHTSPEED_DEMO): a stand-in for Lightspeed that keeps its "items"
    in ``store`` (the cache) and never calls Lightspeed. Same register/link behaviour, so the
    admin pages can be shown and tried without a Lightspeed account."""

    ITEMS_KEY = "nmbgmr:lightspeed:demo:items"
    ACCOUNT = "demo"

    def __init__(self, store):  # noqa: D107  (no tokens, no HTTP)
        self.demo_store = store
        self.account_id = self.ACCOUNT

    def _items(self):
        return dict(self.demo_store.get(self.ITEMS_KEY) or {})

    def access_token(self, force=False):
        return "demo"

    def exchange_code(self, code, redirect_uri=None):
        return "demo"

    def get_account_id(self):
        return self.ACCOUNT

    def find_items_by_sku(self, sku):
        item = self._items().get(sku)
        return [item] if item else []

    def create_item(self, payload):
        items = self._items()
        item = {**payload, "itemID": str(900000 + len(items) + 1)}
        items[payload["customSku"]] = item
        self.demo_store.set(self.ITEMS_KEY, items, timeout=0)
        return item
