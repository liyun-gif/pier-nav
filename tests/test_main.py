# -*- coding: utf-8 -*-
"""Pier 后端纯逻辑单元测试（标准库 unittest，无第三方依赖也能跑）。

用法：python -m unittest discover -s tests -v
"""
import asyncio
import importlib.util
import json
import os
import sys
import tempfile
import types
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = tempfile.mkdtemp(prefix="pier-test-")
os.environ["DATA_DIR"] = DATA_DIR
os.environ.pop("DOCKER_API_URL", None)


def _load_module():
    try:
        import fastapi  # noqa: F401
        import httpx  # noqa: F401
    except Exception:
        fa = types.ModuleType("fastapi")

        class _App:
            def __init__(self, **kw):
                pass
            def mount(self, *a, **k):
                pass
            def get(self, *a, **k):
                return lambda f: f
            def post(self, *a, **k):
                return lambda f: f
            def put(self, *a, **k):
                return lambda f: f
            def delete(self, *a, **k):
                return lambda f: f
            def middleware(self, *a, **k):
                return lambda f: f

        fa.FastAPI = _App
        fa.HTTPException = Exception
        fa.Request = type("Request", (), {})
        res = types.ModuleType("fastapi.responses")
        res.FileResponse = type("FileResponse", (), {"__init__": lambda self, *a, **k: None})
        res.JSONResponse = type("JSONResponse", (), {"__init__": lambda self, *a, **k: None})
        res.Response = type("Response", (), {"__init__": lambda self, *a, **k: None})
        res.HTMLResponse = type("HTMLResponse", (), {"__init__": lambda self, *a, **k: None})
        res.RedirectResponse = type("RedirectResponse", (), {"__init__": lambda self, *a, **k: None})
        st = types.ModuleType("fastapi.staticfiles")
        st.StaticFiles = type("StaticFiles", (), {"__init__": lambda self, *a, **k: None})
        sys.modules["fastapi"] = fa
        sys.modules["fastapi.responses"] = res
        sys.modules["fastapi.staticfiles"] = st
        hx = types.ModuleType("httpx")
        hx.Timeout = type("Timeout", (), {"__init__": lambda self, *a, **k: None})
        hx.Limits = type("Limits", (), {"__init__": lambda self, *a, **k: None})
        hx.AsyncClient = type("AsyncClient", (), {"__init__": lambda self, *a, **k: None})
        hx.AsyncHTTPTransport = type("AsyncHTTPTransport", (), {"__init__": lambda self, *a, **k: None})
        sys.modules["httpx"] = hx
    spec = importlib.util.spec_from_file_location("pier_main", os.path.join(ROOT, "app", "main.py"))
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


main = _load_module()


class FakeRequest:
    def __init__(self, host):
        self.headers = {"host": host}


class Base(unittest.TestCase):
    def setUp(self):
        main.state.update({
            "last_scan": 0.0, "scanning": False, "services": [], "unlisted": [],
            "stats": {"total_containers": 0, "running_containers": 0},
            "last_error": "", "config_error": "",
        })
        main.LAST_GOOD.clear()
        main.SCAN_BASES.clear()
        if main.CONFIG_PATH.exists():
            main.CONFIG_PATH.unlink()


class TestUrlAndHost(Base):
    def test_normalize_url(self):
        n = main.normalize_url
        self.assertEqual(n("192.168.1.100:8096"), "http://192.168.1.100:8096")
        self.assertEqual(n("  https://a.b/c?x=1 "), "https://a.b/c?x=1")
        self.assertEqual(n(""), "")
        self.assertEqual(n("ftp://a.b"), "")
        self.assertEqual(n("http://"), "")
        self.assertTrue(n("javascript:alert(1)").startswith("http://"))

    def test_clean_lan_host(self):
        c = main._clean_lan_host
        self.assertEqual(c("http://192.168.1.100:3390/"), "192.168.1.100")
        self.assertEqual(c("192.168.1.100"), "192.168.1.100")
        self.assertEqual(c("[fe80::1]:3390"), "fe80::1")
        self.assertEqual(c(""), "")

    def test_parse_host_header(self):
        p = main.parse_host_header
        self.assertEqual(p(FakeRequest("192.168.1.100:3390")), "192.168.1.100")
        self.assertEqual(p(FakeRequest("[::1]:3390")), "::1")
        self.assertEqual(p(FakeRequest("pier.example.fnos.net")), "pier.example.fnos.net")

    def test_host_for_url_brackets_ipv6(self):
        self.assertEqual(main.host_for_url("::1"), "[::1]")
        self.assertEqual(main.host_for_url("192.168.1.100"), "192.168.1.100")

    def test_client_host_ip_stays_domain_falls_back_to_lan(self):
        cfg = json.loads(json.dumps(main.DEFAULT_CONFIG))
        cfg["settings"]["lan_host"] = "192.168.1.100"
        self.assertEqual(main.client_host_from_request(FakeRequest("192.168.1.100:3390"), cfg), "192.168.1.100")
        self.assertEqual(main.client_host_from_request(FakeRequest("pier.example.fnos.net"), cfg), "192.168.1.100")
        cfg["settings"]["lan_host"] = ""
        got = main.client_host_from_request(FakeRequest("pier.example.fnos.net"), cfg)
        self.assertNotEqual(got, "pier.example.fnos.net")

    def test_build_payload_url_injection(self):
        cfg = json.loads(json.dumps(main.DEFAULT_CONFIG))
        cfg["settings"]["lan_host"] = "192.168.1.100"
        main.load_config = lambda: json.loads(json.dumps(cfg))
        main.state["services"] = [{
            "key": "k1", "name": "T", "group": "g", "url": "http://{client_host}:8080/login",
            "extra_ports": [{"port": 8081, "scheme": "http", "path": "/admin", "title": "A"}],
            "online": True, "pinned": False, "container_name": "c1",
        }]
        p = main.build_payload(FakeRequest("pier.example.fnos.net"))
        self.assertEqual(p["services"][0]["url"], "http://192.168.1.100:8080/login")
        self.assertEqual(p["services"][0]["extra_ports"][0]["url"], "http://192.168.1.100:8081/admin")
        self.assertEqual(p["meta"]["client_host"], "192.168.1.100")
        p2 = main.build_payload(FakeRequest("[::1]:3390"))
        self.assertEqual(p2["meta"]["client_host"], "[::1]")


class TestPayloadOrdering(Base):
    def test_pinned_and_service_order_and_alias(self):
        cfg = json.loads(json.dumps(main.DEFAULT_CONFIG))
        cfg["group_aliases"] = {"old": "新分组"}
        cfg["group_order"] = ["新分组"]
        cfg["service_order"] = ["b", "a"]
        main.load_config = lambda: json.loads(json.dumps(cfg))
        main.state["services"] = [
            {"key": "a", "name": "A", "group": "old", "url": "http://x/", "pinned": False, "extra_ports": []},
            {"key": "b", "name": "B", "group": "zzz", "url": "http://x/", "pinned": True, "extra_ports": []},
            {"key": "c", "name": "C", "group": "old", "url": "http://x/", "pinned": False, "extra_ports": []},
        ]
        p = main.build_payload(FakeRequest("10.0.0.9"))
        keys = [s["key"] for s in p["services"]]
        self.assertEqual(keys[0], "b")
        self.assertEqual(keys[1:], ["a", "c"])
        self.assertEqual(p["services"][1]["group"], "新分组")
        self.assertEqual(p["groups"][0], "新分组")
        self.assertEqual(p["services"][1]["raw_group"], "old")


class TestOverrides(Base):
    def test_apply_overrides(self):
        base = {"name": "auto", "group": "g", "url": "http://x/", "hidden": False, "pinned": False, "note": ""}
        o = main.apply_overrides(dict(base), {"alias": "", "url": "", "group": "", "icon": "", "note": "", "pinned": False, "hidden": False})
        self.assertFalse(o["overridden"])
        self.assertEqual(o["name"], "auto")
        o2 = main.apply_overrides(dict(base), {"alias": "N", "url": "http://y/", "pinned": True})
        self.assertTrue(o2["overridden"])
        self.assertEqual((o2["name"], o2["url"], o2["pinned"]), ("N", "http://y/", True))

    def test_reapply_inmemory_hide_unhide(self):
        base = {"key": "c1", "name": "auto", "group": "g", "url": "http://x/", "hidden": False, "pinned": False}
        main.SCAN_BASES.extend([{"base": base, "label_hidden": False, "available_ports": []}])
        main.state["services"] = [base]
        cfg = json.loads(json.dumps(main.DEFAULT_CONFIG))
        cfg["services"] = {"c1": {"hidden": True}}
        main.reapply_inmemory(cfg)
        self.assertEqual(main.state["services"], [])
        cfg["services"] = {"c1": {"hidden": False, "alias": "改名"}}
        main.reapply_inmemory(cfg)
        self.assertEqual(len(main.state["services"]), 1)
        self.assertEqual(main.state["services"][0]["name"], "改名")

    def test_reapply_label_hidden(self):
        base = {"key": "pier", "name": "pier", "group": "g", "url": "http://x/", "hidden": False, "pinned": False}
        main.SCAN_BASES.extend([{"base": base, "label_hidden": True, "available_ports": []}])
        cfg = json.loads(json.dumps(main.DEFAULT_CONFIG))
        main.reapply_inmemory(cfg)
        self.assertEqual(main.state["services"], [])
        cfg["services"] = {"pier": {"hidden": False}}
        main.reapply_inmemory(cfg)
        self.assertEqual(len(main.state["services"]), 1)


class TestParsers(Base):
    def test_page_parser(self):
        p = main.PageParser()
        p.feed('<html><head><link rel="apple-touch-icon" href="/a.png">'
               '<link rel="shortcut icon" href="/fav.ico"><link rel="icon" href="/fav2.png">'
               '<title> Sign in - My App </title></head></html>')
        self.assertEqual(p.title, "Sign in - My App")
        icons = p.sorted_icons
        self.assertEqual(icons[-1], "/a.png")
        self.assertCountEqual(icons[:2], ["/fav.ico", "/fav2.png"])

    def test_icon_ext(self):
        e = main.icon_ext
        self.assertEqual(e(b"\x89PNG\r\n\x1a\nxx"), "png")
        self.assertEqual(e(b"<svg xmlns='x'></svg>"), "svg")
        self.assertEqual(e(b"\x00\x00\x01\x00rest"), "ico")
        self.assertEqual(e(b"RIFF0000WEBPVP8"), "webp")
        self.assertIsNone(e(b"not an image"))
        self.assertIsNone(e(b""))

    def test_remap_icon_url(self):
        out = main.remap_icon_url("/fav.ico", "http://127.0.0.1:8080/x", "http", 8080)
        self.assertEqual(out[0], "http://127.0.0.1:8080/fav.ico")


class TestSanitizeConfig(Base):
    def test_sanitize(self):
        raw = {
            "services": {
                "c1": {"alias": "A", "url": "192.168.1.100:8080", "hidden": True, "bogus": 1},
                "bad": "not-a-dict",
            },
            "custom_links": [
                {"name": "路由器", "url": "192.168.1.1", "group": "", "pinned": True},
                {"name": "", "url": "http://x"},
            ],
            "group_aliases": {"a": "A"},
            "service_order": ["k1", "", 3, "k1"],
            "settings": {"default_group": "我的组", "lan_host": "http://192.168.1.100:3390", "evil": "x"},
        }
        cfg = main.sanitize_config(raw)
        self.assertEqual(cfg["services"]["c1"]["url"], "http://192.168.1.100:8080")
        self.assertTrue(cfg["services"]["c1"]["hidden"])
        self.assertNotIn("bad", cfg["services"])
        self.assertEqual(cfg["custom_links"][0]["url"], "http://192.168.1.1")
        self.assertEqual(cfg["custom_links"][0]["group"], "自定义")
        self.assertEqual(len(cfg["custom_links"]), 1)
        self.assertEqual(cfg["service_order"], ["k1", "k1"])
        self.assertNotIn("evil", cfg["settings"])
        self.assertEqual(cfg["settings"]["default_group"], "我的组")


class TestScanGuards(Base):
    def test_run_scan_guarded_resets_scanning_on_error(self):
        orig = main.scan_once

        async def boom():
            raise RuntimeError("boom")

        main.scan_once = boom
        try:
            asyncio.run(main.run_scan_guarded())
        finally:
            main.scan_once = orig
        self.assertFalse(main.state["scanning"])
        self.assertIn("boom", main.state["last_error"])

    def test_scan_worker_runs_on_demand(self):
        orig = main.scan_once
        calls = []

        async def fake_scan():
            calls.append(1)
            main.state["scanning"] = False

        main.scan_once = fake_scan
        orig_interval = main.SCAN_INTERVAL
        main.SCAN_INTERVAL = 3600

        async def runner():
            task = asyncio.create_task(main.scan_worker())
            await asyncio.sleep(0)
            await asyncio.sleep(0.05)
            n1 = len(calls)
            main.schedule_scan()
            await asyncio.sleep(0.05)
            task.cancel()
            try:
                await task
            except asyncio.CancelledError:
                pass
            return n1, len(calls)

        try:
            n1, n2 = asyncio.run(runner())
        finally:
            main.scan_once = orig
            main.SCAN_INTERVAL = orig_interval
        self.assertGreaterEqual(n1, 1)
        self.assertGreaterEqual(n2, n1)


if __name__ == "__main__":
    unittest.main(verbosity=2)


class TestAccessGate(Base):
    def test_login_page_has_form(self):
        html = main._login_page()
        self.assertIn("name=\"token\"", html)
        self.assertIn('action="/"', html)
        self.assertIn("PIER_TOKEN", html)

    def test_access_token_default_off(self):
        # 未设置 PIER_TOKEN 时默认关闭（空字符串）
        self.assertEqual(main.ACCESS_TOKEN, "")
