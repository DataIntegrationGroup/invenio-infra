"""Tests for nmbgmr_site.lightspeed_client (no Invenio, no network).

    cd image/site && python3 -m unittest discover -s tests -v
"""

import unittest

from nmbgmr_site.lightspeed_client import (
    DESCRIPTION_MAX,
    DemoLightspeedClient,
    LightspeedClient,
    LightspeedError,
    MemoryTokenStore,
    NotConnected,
    base_sku,
    item_description,
    item_payload,
    normalize_price,
    suggested_items,
)


class Response:
    def __init__(self, status, body=None, headers=None):
        self.status_code = status
        self._body = body
        self.headers = headers or {}
        self.text = str(body)

    def json(self):
        if self._body is None:
            raise ValueError("no JSON")
        return self._body


class Cache(dict):
    """Flask-Caching's get/set/add/delete over a dict."""

    def set(self, k, v, timeout=None):
        self[k] = v

    def add(self, k, v, timeout=None):
        if k in self:
            return False
        self[k] = v
        return True

    def delete(self, k):
        self.pop(k, None)


class FakeSession:
    """Replays queued responses; records every call."""

    def __init__(self, token_responses=(), api_responses=()):
        self.token_responses = list(token_responses)
        self.api_responses = list(api_responses)
        self.token_calls = []
        self.api_calls = []

    def post(self, url, data=None, timeout=None):
        self.token_calls.append(data)
        return self.token_responses.pop(0)

    def request(self, method, url, params=None, json=None, timeout=None, headers=None):
        self.api_calls.append({"method": method, "url": url, "params": params, "json": json,
                               "auth": headers["Authorization"]})
        return self.api_responses.pop(0)


def token(access="A1", refresh="R2", expires_in=3600):
    body = {"access_token": access, "expires_in": expires_in, "token_type": "bearer"}
    if refresh:
        body["refresh_token"] = refresh
    return Response(200, body)


def client(session, refresh="R1", account_id="77"):
    return LightspeedClient("cid", "secret", MemoryTokenStore(refresh), session=session,
                            account_id=account_id, sleep=lambda s: None)


class PureHelpers(unittest.TestCase):
    def test_base_sku(self):
        self.assertEqual(base_sku("Open-file Geologic Map", "318"), "OF-GM-318")
        self.assertEqual(base_sku("Open-file Report", " 454ad "), "OFR-454AD")
        self.assertEqual(base_sku("Geologic Map", "84"), "GM-84")
        self.assertIsNone(base_sku("Other", "1"))
        self.assertIsNone(base_sku("Bulletin", ""))
        self.assertIsNone(base_sku(None, "5"))

    def test_suggested_items_one_per_format(self):
        items = suggested_items("Open-file Geologic Map", "318")
        self.assertEqual([i["sku"] for i in items], ["OF-GM-318", "OF-GM-318-CD"])
        self.assertEqual([i["sku"] for i in suggested_items("Other", "1")], [None, None])
        custom = [{"key": "flat", "label": "Flat sheet", "sku_suffix": "-F"}]
        self.assertEqual(suggested_items("Geologic Map", "84", custom)[0]["sku"], "GM-84-F")

    def test_normalize_price(self):
        self.assertEqual(normalize_price("12"), "12.00")
        self.assertEqual(normalize_price("$1,012.5"), "1012.50")
        self.assertIsNone(normalize_price("  "))
        self.assertIsNone(normalize_price(None))
        for bad in ("abc", "-1", "1.005"):
            with self.assertRaises(ValueError):
                normalize_price(bad)

    def test_description(self):
        self.assertEqual(item_description("Open-file Geologic Map", "318", "Geologic map of  Cedar Hill"),
                         "OF-GM 318: Geologic map of Cedar Hill")
        self.assertEqual(item_description("Open-file Geologic Map", "318", "X", "CD/DVD", first_format=False),
                         "OF-GM 318: X (CD/DVD)")
        long = item_description("Bulletin", "1", "word " * 100, "CD/DVD", first_format=False)
        self.assertLessEqual(len(long), DESCRIPTION_MAX)
        self.assertTrue(long.endswith("… (CD/DVD)"))

    def test_payload(self):
        self.assertEqual(item_payload("d", "S-1"), {"description": "d", "customSku": "S-1", "itemType": "default"})
        p = item_payload("d", "S-1", price="12.00", category_id=5)
        self.assertEqual(p["categoryID"], "5")
        self.assertEqual(p["Prices"], {"ItemPrice": [{"amount": "12.00", "useType": "Default"}]})


class Tokens(unittest.TestCase):
    def test_refresh_rotates_and_saves_before_use(self):
        s = FakeSession([token("A1", "R2")], [Response(200, {"Item": []})])
        c = client(s)
        c.find_items_by_sku("X")
        self.assertEqual(s.token_calls[0]["grant_type"], "refresh_token")
        self.assertEqual(s.token_calls[0]["refresh_token"], "R1")
        self.assertEqual(c.store.get_refresh_token(), "R2")
        self.assertEqual(s.api_calls[0]["auth"], "Bearer A1")

    def test_refresh_without_new_refresh_token_keeps_old(self):
        s = FakeSession([token("A1", refresh=None)], [Response(200, {})])
        c = client(s)
        c.find_items_by_sku("X")
        self.assertEqual(c.store.get_refresh_token(), "R1")

    def test_access_token_reused(self):
        s = FakeSession([token()], [Response(200, {}), Response(200, {})])
        c = client(s)
        c.find_items_by_sku("X")
        c.find_items_by_sku("Y")
        self.assertEqual(len(s.token_calls), 1)

    def test_not_connected(self):
        with self.assertRaises(NotConnected):
            client(FakeSession(), refresh=None).find_items_by_sku("X")

    def test_refused_refresh_is_not_connected(self):
        s = FakeSession([Response(400, {"error": "invalid_grant"})])
        with self.assertRaises(NotConnected) as ctx:
            client(s).find_items_by_sku("X")
        self.assertEqual(ctx.exception.status, 409)

    def test_exchange_code(self):
        s = FakeSession([token("A9", "R9")])
        c = client(s, refresh=None)
        c.exchange_code("CODE", "https://repo/cb")
        self.assertEqual(s.token_calls[0], {"client_id": "cid", "client_secret": "secret",
                                            "grant_type": "authorization_code", "code": "CODE",
                                            "redirect_uri": "https://repo/cb"})
        self.assertEqual(c.store.get_refresh_token(), "R9")

    def test_401_refreshes_once(self):
        s = FakeSession([token("A1", "R2"), token("A2", "R3")],
                        [Response(401, {"message": "expired"}), Response(200, {"Item": []})])
        client(s).find_items_by_sku("X")
        self.assertEqual([c["auth"] for c in s.api_calls], ["Bearer A1", "Bearer A2"])

    def test_cache_shared(self):
        cache = Cache()
        s = FakeSession([token("A1")], [Response(200, {}), Response(200, {})])
        c = LightspeedClient("cid", "secret", MemoryTokenStore("R1"), session=s, account_id="1",
                             access_cache=cache)
        c.find_items_by_sku("X")
        c2 = LightspeedClient("cid", "secret", MemoryTokenStore("R1"), session=s, account_id="1",
                              access_cache=cache)
        c2.find_items_by_sku("Y")
        self.assertEqual(len(s.token_calls), 1)


    def test_waits_for_another_process_refreshing(self):
        cache = Cache({LightspeedClient.LOCK_KEY: 1})
        s = FakeSession([], [Response(200, {})])
        c = LightspeedClient("cid", "secret", MemoryTokenStore("R1"), session=s, account_id="1",
                             access_cache=cache)

        def sleep(_):  # the other process finishes its refresh
            cache[LightspeedClient.ACCESS_KEY] = "SHARED"

        c.sleep = sleep
        c.find_items_by_sku("X")
        self.assertEqual(s.token_calls, [])
        self.assertEqual(s.api_calls[0]["auth"], "Bearer SHARED")

    def test_lock_released_after_refresh(self):
        cache = Cache()
        s = FakeSession([Response(400, {"error": "invalid_grant"})])
        c = LightspeedClient("cid", "secret", MemoryTokenStore("R1"), session=s, account_id="1",
                             access_cache=cache)
        with self.assertRaises(NotConnected):
            c.access_token()
        self.assertNotIn(LightspeedClient.LOCK_KEY, cache)


class Items(unittest.TestCase):
    def test_register_creates(self):
        s = FakeSession([token()], [Response(200, {"@attributes": {"count": "0"}}),
                                    Response(200, {"Item": {"itemID": "501", "customSku": "OF-GM-318"}})])
        item, created = client(s).register(item_payload("d", "OF-GM-318", "10.00"))
        self.assertTrue(created)
        self.assertEqual(item["itemID"], "501")
        self.assertEqual(s.api_calls[0]["params"], {"customSku": "OF-GM-318"})
        self.assertTrue(s.api_calls[1]["url"].endswith("/API/V3/Account/77/Item.json"))
        self.assertEqual(s.api_calls[1]["method"], "POST")
        self.assertEqual(s.api_calls[1]["json"]["Prices"]["ItemPrice"][0]["amount"], "10.00")

    def test_register_links_existing(self):
        s = FakeSession([token()], [Response(200, {"Item": {"itemID": "9", "customSku": "OF-GM-318"}})])
        item, created = client(s).register(item_payload("d", "OF-GM-318"))
        self.assertFalse(created)
        self.assertEqual(item["itemID"], "9")
        self.assertEqual(len(s.api_calls), 1)

    def test_register_refuses_duplicate_skus(self):
        s = FakeSession([token()], [Response(200, {"Item": [{"itemID": "1"}, {"itemID": "2"}]})])
        with self.assertRaises(LightspeedError) as ctx:
            client(s).register(item_payload("d", "S"))
        self.assertIn("1, 2", str(ctx.exception))

    def test_account_discovered(self):
        s = FakeSession([token()], [Response(200, {"Account": {"accountID": "123"}}), Response(200, {})])
        c = client(s, account_id=None)
        c.find_items_by_sku("X")
        self.assertTrue(s.api_calls[1]["url"].endswith("/Account/123/Item.json"))

    def test_rate_limited_retries_once(self):
        waits = []
        s = FakeSession([token()], [Response(429, {}, {"Retry-After": "3"}), Response(200, {})])
        c = client(s)
        c.sleep = waits.append
        c.find_items_by_sku("X")
        self.assertEqual(waits, [3.0])

    def test_error_message(self):
        s = FakeSession([token()], [Response(400, {"message": "customSku too long"})])
        with self.assertRaises(LightspeedError) as ctx:
            client(s).create_item(item_payload("d", "S"))
        self.assertIn("customSku too long", str(ctx.exception))


class Demo(unittest.TestCase):
    def test_register_then_link(self):
        store = Cache()
        c = DemoLightspeedClient(store)
        item, created = c.register(item_payload("d", "OF-GM-318", "12.00"))
        self.assertTrue(created)
        self.assertEqual(item["itemID"], "900001")
        again, created = DemoLightspeedClient(store).register(item_payload("d", "OF-GM-318"))
        self.assertFalse(created)
        self.assertEqual(again["itemID"], "900001")
        other, _ = c.register(item_payload("d", "OF-GM-318-CD"))
        self.assertEqual(other["itemID"], "900002")
        self.assertEqual(c.get_account_id(), "demo")


if __name__ == "__main__":
    unittest.main()
