import asyncio
import hashlib
import hmac
import html
import ipaddress
import json
import os
import re
import shutil
import socket
import threading
import time
from contextlib import asynccontextmanager
from html.parser import HTMLParser
from pathlib import Path
from typing import Any
from urllib.parse import urljoin, urlparse

import httpx
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles

APP_VERSION = "2.1.0"
# 构建号：每次发布请改这里（或用环境变量 PIER_BUILD 覆盖），方便确认 NAS 上跑的是哪一版
APP_BUILD = os.environ.get("PIER_BUILD", "").strip() or "2026.12.28.1"

BASE_DIR = Path(__file__).resolve().parent.parent
STATIC_DIR = BASE_DIR / "static"
DATA_DIR = Path(os.environ.get("DATA_DIR", "/data"))
ICONS_DIR = DATA_DIR / "icons"
CONFIG_PATH = DATA_DIR / "config.json"
CACHE_PATH = DATA_DIR / "scan_cache.json"
DOCKER_SOCK = os.environ.get("DOCKER_SOCK", "/var/run/docker.sock")
DOCKER_API_URL = os.environ.get("DOCKER_API_URL", "")
PROBE_HOST = os.environ.get("PROBE_HOST", "127.0.0.1")
SCAN_INTERVAL = float(os.environ.get("SCAN_INTERVAL", "60"))
# 可选访问口令：设置 PIER_TOKEN 后，页面和接口都要求带上 ?token=xxx（会写 cookie），
# 不设置（默认）则不启用，行为与之前完全一致。
ACCESS_TOKEN = os.environ.get("PIER_TOKEN", "").strip()
# 最后一层兜底主机：Host 不是 IP、没配 lan_host/LAN_HOST、自动探测也失败时才用到
FALLBACK_HOST = os.environ.get("FALLBACK_HOST", "127.0.0.1").strip() or "127.0.0.1"

NON_WEB_PRIVATE_PORTS = {
    21, 22, 25, 53, 69, 110, 143, 389, 445, 465, 587, 993, 995,
    1433, 1434, 1521, 1883, 2181, 2379, 2380, 3306, 33060, 3389,
    5432, 5671, 5672, 6379, 6380, 9042, 9092, 11211, 27017, 27018,
    26379, 16379, 25672, 4369,
} | set(range(5900, 5911))

# host 网络容器没有 Docker 端口映射，只能从镜像声明 / 环境变量里猜端口
HOST_PORT_ENV_KEYS = {
    "PORT", "WEB_PORT", "HTTP_PORT", "HTTPS_PORT", "SERVER_PORT",
    "LISTEN_PORT", "APP_PORT", "UI_PORT", "NAV_PORT",
}

GENERIC_TITLES = {
    "login", "sign in", "signin", "log in", "登录", "登陆", "登录页",
    "loading", "loading...", "loading…", "加载中", "加载中...", "首页", "主页",
    "后台", "后台管理", "管理后台", "dashboard", "home", "index", "index of",
    "系统登录", "用户登录", "欢迎", "welcome",
}

DEFAULT_CONFIG: dict[str, Any] = {
    "services": {},
    "custom_links": [],
    "group_aliases": {},
    "group_order": [],
    "service_order": [],
    "settings": {"default_group": "独立服务", "lan_host": ""},
}

SETTINGS_KEYS = ("default_group", "lan_host")

_config_lock = threading.Lock()
_scan_lock = asyncio.Lock()
_scan_event: asyncio.Event | None = None
_icon_fail_cache: dict[str, float] = {}
_corrupt_backup_done: set[str] = set()
_auto_lan_host: str | None = None

LAST_GOOD: dict[str, dict[str, Any]] = {}
# 最近一次扫描得到的「未套用用户覆盖」的服务快照，用于修改配置后立即生效（无需等下一轮扫描）
SCAN_BASES: list[dict[str, Any]] = []

state: dict[str, Any] = {
    "last_scan": 0.0,
    "scanning": False,
    "services": [],
    "unlisted": [],
    "stats": {"total_containers": 0, "running_containers": 0},
    "last_error": "",
    "config_error": "",
}


def load_config() -> dict[str, Any]:
    with _config_lock:
        try:
            if CONFIG_PATH.exists():
                raw = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                if not isinstance(raw, dict):
                    raise ValueError("config root must be a JSON object")
                merged = json.loads(json.dumps(DEFAULT_CONFIG))
                merged.update(raw)
                merged["settings"] = {**DEFAULT_CONFIG["settings"], **(raw.get("settings") or {})}
                state["config_error"] = ""
                return merged
        except Exception as e:
            state["config_error"] = f"config.json 读取失败（{type(e).__name__}），当前按默认配置运行，请检查后重新保存"
            key = str(CONFIG_PATH)
            if key not in _corrupt_backup_done:
                _corrupt_backup_done.add(key)
                try:
                    if CONFIG_PATH.exists():
                        shutil.copyfile(
                            CONFIG_PATH,
                            CONFIG_PATH.with_name(f"config.json.corrupt-{int(time.time())}"),
                        )
                except Exception:
                    pass
        return json.loads(json.dumps(DEFAULT_CONFIG))


def save_config(cfg: dict[str, Any]) -> None:
    with _config_lock:
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_PATH.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
        try:
            if CONFIG_PATH.exists():
                shutil.copyfile(CONFIG_PATH, CONFIG_PATH.with_name("config.json.bak"))
        except Exception:
            pass
        try:
            os.replace(tmp, CONFIG_PATH)
        except Exception:
            # 个别文件系统 / Windows 上 os.replace 可能不可用（跨设备、权限、特殊路径），退化直接写
            CONFIG_PATH.write_text(json.dumps(cfg, ensure_ascii=False, indent=2), encoding="utf-8")
            try:
                tmp.unlink()
            except Exception:
                pass
        state["config_error"] = ""


def normalize_url(raw: str) -> str:
    """补全 http:// 并校验 scheme，返回空字符串表示地址无效。"""
    u = (raw or "").strip()
    if not u:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", u):
        u = "http://" + u
    try:
        p = urlparse(u)
    except Exception:
        return ""
    if p.scheme.lower() not in ("http", "https") or not p.netloc:
        return ""
    return u


def _clean_lan_host(raw: str) -> str:
    v = (raw or "").strip()
    v = re.sub(r"^[a-zA-Z][a-zA-Z0-9+.\-]*://", "", v).strip("/")
    v = v.split("/")[0].strip()
    if v.startswith("[") and "]" in v:
        v = v[1:v.find("]")]
    if ":" in v and v.count(":") == 1:  # host:port -> host
        v = v.split(":", 1)[0]
    return v[:120]


def docker_client() -> httpx.AsyncClient:
    if DOCKER_API_URL:
        return httpx.AsyncClient(base_url=DOCKER_API_URL.rstrip("/"), timeout=httpx.Timeout(20.0), trust_env=False)
    transport = httpx.AsyncHTTPTransport(uds=DOCKER_SOCK)
    return httpx.AsyncClient(transport=transport, base_url="http://docker", timeout=httpx.Timeout(20.0), trust_env=False)


class PageParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.in_title = False
        self.title_parts: list[str] = []
        self.icons: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = {k.lower(): (v or "") for k, v in attrs}
        t = tag.lower()
        if t == "title":
            self.in_title = True
        elif t == "link":
            rel = " ".join(a.get("rel", "").lower().split())
            href = a.get("href", "").strip()
            if href and "icon" in rel:
                prio = 0 if rel in ("icon", "shortcut icon") else (2 if "apple" in rel else 1)
                self.icons.append(f"{prio:02d}:{href}")

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "title":
            self.in_title = False

    def handle_data(self, data: str) -> None:
        if self.in_title:
            self.title_parts.append(data)

    @property
    def title(self) -> str:
        t = re.sub(r"\s+", " ", "".join(self.title_parts)).strip()
        return html.unescape(t)[:160]

    @property
    def sorted_icons(self) -> list[str]:
        return [x[3:] for x in sorted(set(self.icons))]


def is_html_content(ctype: str, body: bytes) -> bool:
    if "text/html" in ctype.lower() or "application/xhtml" in ctype.lower():
        return True
    snippet = body[:16384].decode("utf-8", "ignore").lower()
    return bool(re.search(r"<!doctype\s+html|<html[\s>]|<head[\s>]|<div\s+id=[\"'](?:root|app)[\"']", snippet))


def clean_group_name(raw: str) -> str:
    if not raw:
        return ""
    return re.sub(r"\s+", " ", raw.replace("_", " ")).strip()


def clean_container_name(raw: str) -> str:
    return raw.strip().lstrip("/")


def friendly_fallback_name(container_name: str, project: str) -> str:
    n = container_name
    if project and n.startswith(project + "-"):
        n = n[len(project) + 1:]
    n = re.sub(r"-\d+$", "", n)
    return n or container_name


def icon_ext(data: bytes) -> str | None:
    if not data or len(data) > 2 * 1024 * 1024:
        return None
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"GIF8"):
        return "gif"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "webp"
    if data.startswith(b"\x00\x00\x01\x00") or data.startswith(b"\x00\x00\x02\x00"):
        return "ico"
    head = data[:512].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith(b"<svg") or (head.startswith(b"<?xml") and b"<svg" in data[:2048].lower()):
        return "svg"
    return None


async def fetch_icon(client: httpx.AsyncClient, urls: list[str], sem: asyncio.Semaphore) -> str | None:
    for u in urls[:6]:
        if not u:
            continue
        if u.startswith("data:"):
            if u.startswith("data:image") and len(u) < 120000:
                return u
            continue
        key = hashlib.sha1(u.encode()).hexdigest()[:40]
        if _icon_fail_cache.get(key, 0) > time.time():
            continue
        for ext in ("png", "ico", "svg", "jpg", "webp", "gif"):
            p = ICONS_DIR / f"{key}.{ext}"
            if p.exists() and (time.time() - p.stat().st_mtime) < 7 * 86400 and p.stat().st_size > 0:
                return f"/icons/{p.name}"
        saved = await _download_icon(client, u, key, sem)
        if saved:
            return saved
        _icon_fail_cache[key] = time.time() + 3600  # 失败也缓存，避免每轮都重试
    return None


async def _download_icon(client: httpx.AsyncClient, url: str, key: str, sem: asyncio.Semaphore) -> str | None:
    async with sem:
        try:
            async with client.stream("GET", url, follow_redirects=True) as r:
                if r.status_code >= 400:
                    return None
                ctype = r.headers.get("content-type", "")
                if "text/html" in ctype.lower():
                    return None
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) > 2 * 1024 * 1024:
                        break
                ext = icon_ext(bytes(buf))
                if not ext:
                    return None
                ICONS_DIR.mkdir(parents=True, exist_ok=True)
                fname = f"{key}.{ext}"
                (ICONS_DIR / fname).write_bytes(bytes(buf))
                return f"/icons/{fname}"
        except Exception:
            return None


def remap_icon_url(href: str, final_url: str, probe_scheme: str, port: int) -> list[str]:
    abs_u = urljoin(final_url, href)
    out: list[str] = []
    try:
        p = urlparse(abs_u)
        host = p.hostname or ""
        if host in ("localhost", "127.0.0.1", "0.0.0.0", PROBE_HOST, "::1") or p.port == port:
            scheme = p.scheme or probe_scheme
            mapped = f"{scheme}://{PROBE_HOST}:{port}{p.path or '/'}"
            if p.query:
                mapped += "?" + p.query
            out.append(mapped)
            out.append(abs_u)
        else:
            out.append(abs_u)
            out.append(f"{probe_scheme}://{PROBE_HOST}:{port}{p.path or '/favicon.ico'}")
    except Exception:
        out.append(abs_u)
    return list(dict.fromkeys(out))


async def probe_port(http_client: httpx.AsyncClient, port: int) -> dict[str, Any] | None:
    for scheme in ("http", "https"):
        base = f"{scheme}://{PROBE_HOST}:{port}/"
        start = time.perf_counter()
        try:
            async with http_client.stream("GET", base, follow_redirects=True) as r:
                status = r.status_code
                final_url = str(r.url)
                ctype = r.headers.get("content-type", "")
                buf = bytearray()
                async for chunk in r.aiter_bytes():
                    buf.extend(chunk)
                    if len(buf) >= 65536:
                        break
            latency = int((time.perf_counter() - start) * 1000)
            if status >= 400 and status not in (401, 403):
                return None
            body = bytes(buf)
            if not is_html_content(ctype, body):
                if status in (401, 403, 407):
                    pass  # 反代 basic-auth 之类：纯文本 401/403 也认作网页入口
                elif status in (301, 302, 303, 307, 308) and r.headers.get("location"):
                    pass
                else:
                    return None
            parser = PageParser()
            try:
                parser.feed(body.decode("utf-8", "ignore"))
                parser.close()
            except Exception:
                pass
            path_hint = "/"
            try:
                fu = urlparse(final_url)
                if fu.hostname in (PROBE_HOST, "localhost", "127.0.0.1") and fu.path and fu.path != "/":
                    if not fu.path.startswith("/icons/"):
                        path_hint = fu.path + (("?" + fu.query) if fu.query else "")
            except Exception:
                pass
            icon_urls: list[str] = []
            for href in parser.sorted_icons:
                icon_urls.extend(remap_icon_url(href, final_url, scheme, port))
            icon_urls.append(f"{scheme}://{PROBE_HOST}:{port}/favicon.ico")
            icon_urls = list(dict.fromkeys(icon_urls))
            return {
                "port": port,
                "scheme": scheme,
                "path_hint": path_hint,
                "title": parser.title,
                "icon_urls": icon_urls,
                "latency": latency,
                "online": True,
            }
        except Exception:
            continue
    return None


def is_truthy(v: str | None) -> bool:
    return str(v or "").strip().lower() in ("1", "true", "yes", "on")


def apply_overrides(svc: dict[str, Any], ov: dict[str, Any]) -> dict[str, Any]:
    out = dict(svc)
    if ov.get("alias"):
        out["name"] = ov["alias"]
    if ov.get("group"):
        out["group"] = ov["group"]
    if ov.get("url"):
        out["custom_url"] = ov["url"]
        out["url"] = ov["url"]
    if ov.get("icon"):
        out["icon"] = ov["icon"]
    if ov.get("note"):
        out["note"] = ov["note"]
    if ov.get("hidden") is not None:
        out["hidden"] = bool(ov["hidden"])
    if ov.get("pinned") is not None:
        out["pinned"] = bool(ov["pinned"])
    out["overridden"] = any(v not in (None, "", False) for v in ov.values())
    return out


async def scan_once() -> None:
    async with _scan_lock:
        state["scanning"] = True
        cfg = load_config()
        ov_map: dict[str, dict[str, Any]] = cfg.get("services") or {}
        http_client: httpx.AsyncClient | None = None
        dclient: httpx.AsyncClient = docker_client()
        scan_error = ""
        try:
            resp = await dclient.get("/containers/json", params={"all": 1})
            resp.raise_for_status()
            containers = resp.json()

            now = time.time()
            state["last_scan"] = now
            state["stats"]["total_containers"] = len(containers)
            running = [c for c in containers if c.get("State") == "running"]
            state["stats"]["running_containers"] = len(running)

            candidates: list[dict[str, Any]] = []
            need_inspect: list[dict[str, Any]] = []
            for c in running:
                labels = c.get("Labels") or {}
                cname = clean_container_name((c.get("Names") or ["/"])[0])
                raw_ports = c.get("Ports") or []
                pub_ports: list[dict[str, Any]] = []
                priv_only_ports: list[int] = []
                seen_pub: set[int] = set()
                for p in raw_ports:
                    if not isinstance(p, dict) or p.get("Type") != "tcp":
                        continue
                    priv = p.get("PrivatePort") or 0
                    pub = p.get("PublicPort") or 0
                    bind_ip = p.get("IP") or ""
                    if pub > 0 and pub not in seen_pub:
                        seen_pub.add(pub)
                        pub_ports.append({"host_port": pub, "private_port": priv, "loopback": bind_ip == "127.0.0.1"})
                    elif priv > 0:
                        priv_only_ports.append(priv)
                candidates.append({
                    "c": c, "name": cname, "label_hidden": is_truthy(labels.get("pier.hide")),
                    "ports": pub_ports, "priv_only_ports": priv_only_ports,
                    "labels": labels, "network_mode": "",
                })
                if len(pub_ports) == 0:
                    need_inspect.append(candidates[-1])

            sem_inspect = asyncio.Semaphore(12)

            async def fill_inspect(item: dict[str, Any]) -> None:
                cid = item["c"].get("Id")
                async with sem_inspect:
                    try:
                        r = await dclient.get(f"/containers/{cid}/json")
                        info = r.json()
                        nm = (info.get("HostConfig") or {}).get("NetworkMode") or ""
                        item["network_mode"] = nm
                        if nm == "host":
                            host_ports: set[int] = set()
                            cfg_info = info.get("Config") or {}
                            for key in (cfg_info.get("ExposedPorts") or {}):
                                k = str(key)
                                if k.endswith("/tcp"):
                                    try:
                                        host_ports.add(int(k.split("/")[0]))
                                    except ValueError:
                                        pass
                            for kv in (cfg_info.get("Env") or []):
                                name, _, val = str(kv).partition("=")
                                if name.strip().upper() in HOST_PORT_ENV_KEYS and val.strip().isdigit():
                                    pv = int(val.strip())
                                    if 0 < pv < 65536:
                                        host_ports.add(pv)
                            host_ports = {p for p in host_ports if p not in NON_WEB_PRIVATE_PORTS}
                            item["ports"] = [
                                {"host_port": pp, "private_port": pp, "loopback": False}
                                for pp in sorted(host_ports)
                            ]
                    except Exception:
                        item["network_mode"] = ""

            await asyncio.gather(*(fill_inspect(i) for i in need_inspect))

            http_client = httpx.AsyncClient(
                trust_env=False,
                verify=False,
                follow_redirects=True,
                timeout=httpx.Timeout(connect=2.0, read=3.5, write=2.0, pool=5.0),
                limits=httpx.Limits(max_connections=120, max_keepalive_connections=0),
                headers={"User-Agent": "Mozilla/5.0 (compatible; PierNav/1.0)"},
            )
            icon_sem = asyncio.Semaphore(12)
            sem_probe = asyncio.Semaphore(24)

            async def probe_one_port(port_info: dict[str, Any], labels: dict[str, str]) -> dict[str, Any] | None:
                hp = port_info["host_port"]
                pp = port_info["private_port"]
                force_ports = [t.strip() for t in str(labels.get("pier.port", "")).split(",")]
                if pp in NON_WEB_PRIVATE_PORTS and str(hp) not in force_ports:
                    return None
                async with sem_probe:
                    return await probe_port(http_client, hp)

            async def process_candidate(item: dict[str, Any]) -> dict[str, Any]:
                """只产出「未套用用户覆盖」的基础数据；覆盖统一在汇总阶段套用，便于即时生效。"""
                c = item["c"]
                labels = item["labels"]
                cname = item["name"]
                project = labels.get("com.docker.compose.project", "")
                ov = ov_map.get(cname) or {}
                image = c.get("Image", "")
                status_text = c.get("Status", "")
                health = "healthy" if "(healthy)" in status_text else ("unhealthy" if "(unhealthy)" in status_text else "")
                default_group = labels.get("pier.group") or (clean_group_name(project) if project else cfg["settings"].get("default_group", "独立服务"))
                base = {
                    "key": cname,
                    "container_name": cname,
                    "image": image,
                    "project": project,
                    "group": default_group,
                    "state": c.get("State", "running"),
                    "status_text": status_text,
                    "health": health,
                    "note": labels.get("pier.desc") or "",
                    "pinned": False,
                    "hidden": False,
                    "custom": False,
                    "label_hidden": item["label_hidden"],
                    "overridden": False,
                }
                res: dict[str, Any] = {
                    "key": cname, "base": None, "unlisted": None,
                    "label_hidden": item["label_hidden"], "loopback_only": False, "available_ports": [],
                }

                manual_url = ov.get("url") or labels.get("pier.url") or ""
                if manual_url:
                    res["base"] = {
                        **base,
                        "name": labels.get("pier.name") or friendly_fallback_name(cname, project),
                        "url": labels.get("pier.url") or manual_url,
                        "custom_url": None,
                        "port": None,
                        "scheme": "http",
                        "icon": labels.get("pier.icon") or None,
                        "title": "",
                        "online": None,
                        "latency": None,
                        "extra_ports": [],
                    }
                    return res

                ports_to_probe = list(item.get("ports") or [])
                if labels.get("pier.port"):
                    known = {p["host_port"] for p in ports_to_probe}
                    for tok in str(labels.get("pier.port")).split(","):
                        tok = tok.strip()
                        if tok.isdigit() and int(tok) not in known:
                            ports_to_probe.insert(0, {"host_port": int(tok), "private_port": int(tok), "loopback": False})
                public_nonloop = [p for p in ports_to_probe if not p.get("loopback")]
                probe_list = (public_nonloop or ports_to_probe)[:12]
                force_ports = {t.strip() for t in str(labels.get("pier.port", "")).split(",")}
                res["available_ports"] = [
                    p["host_port"] for p in ports_to_probe
                    if not p.get("loopback") and (p["private_port"] not in NON_WEB_PRIVATE_PORTS or str(p["host_port"]) in force_ports)
                ][:8]

                results = await asyncio.gather(*(probe_one_port(pi, labels) for pi in probe_list))
                good = [r for r in results if r]

                if not good:
                    reason = "未发现可访问的网页界面"
                    if not ports_to_probe:
                        reason = "host 网络容器未发现端口（可加 pier.port 标签指定）" if item.get("network_mode") == "host" else "未映射宿主机端口"
                    res["unlisted"] = {**base, "reason": reason, "available_ports": res["available_ports"]}
                    return res

                preferred_port = None
                lp = labels.get("pier.port")
                if lp and str(lp).strip().isdigit():
                    preferred_port = int(str(lp).strip())

                def score(r: dict[str, Any]) -> tuple[int, int, int]:
                    is_pref = 1 if (preferred_port and r["port"] == preferred_port) else 0
                    non_generic = 0 if (r["title"].lower() in GENERIC_TITLES or re.match(r"^\d{3}\s", r["title"])) else 1
                    return (is_pref, non_generic, -r["port"])

                good.sort(key=score, reverse=True)
                best = good[0]
                # 80/443 同站、以及 title+路径完全相同的端口视为同一入口，避免卡片上多出无意义的副端口
                seen_sig = {(best["path_hint"], (best.get("title") or "").lower())}
                extra_ports = []
                for g in good[1:]:
                    sig = (g["path_hint"], (g.get("title") or "").lower())
                    if sig in seen_sig:
                        continue
                    if best["port"] in (80, 443) and g["port"] in (80, 443):
                        continue
                    seen_sig.add(sig)
                    extra_ports.append({
                        "port": g["port"], "scheme": g["scheme"], "path": g["path_hint"], "title": g.get("title") or "",
                    })

                title = best.get("title") or ""
                fallback_name = friendly_fallback_name(cname, project)
                use_title = bool(title) and title.lower() not in GENERIC_TITLES and len(title) <= 48 and not re.match(r"^\d{3}\s", title)
                clean_t = re.sub(r"^(?:sign in|signin|login|登录|登陆)\s*[-–—|:]\s*", "", title, flags=re.I).strip() if title else ""
                if clean_t and len(clean_t) <= 48 and clean_t.lower() not in GENERIC_TITLES and not re.match(r"^\d{3}\s", clean_t):
                    use_title = True
                    title = clean_t
                default_name = labels.get("pier.name") or (title if use_title else fallback_name)

                icon = labels.get("pier.icon") or None
                if not icon:
                    try:
                        icon = await asyncio.wait_for(fetch_icon(http_client, best["icon_urls"], icon_sem), timeout=6.0)
                    except Exception:
                        icon = None

                res["base"] = {
                    **base,
                    "name": default_name,
                    "url": f"{best['scheme']}://{{client_host}}:{best['port']}{best['path_hint']}",
                    "custom_url": None,
                    "port": best["port"],
                    "scheme": best["scheme"],
                    "icon": icon,
                    "title": title,
                    "online": True,
                    "latency": best["latency"],
                    "extra_ports": extra_ports,
                }
                best_pub = next((pi for pi in ports_to_probe if pi["host_port"] == best["port"]), None)
                res["loopback_only"] = bool(best_pub and best_pub.get("loopback"))
                if res["loopback_only"]:
                    res["available_ports"] = []
                return res

            results = await asyncio.gather(*(process_candidate(i) for i in candidates), return_exceptions=True)
            discovered: list[dict[str, Any]] = []
            unlisted: list[dict[str, Any]] = []
            bases: list[dict[str, Any]] = []
            for r in results:
                if isinstance(r, Exception):
                    # 单个容器解析失败不能拖垮整轮扫描
                    scan_error = f"{type(r).__name__}: {r}"
                    continue
                base = r.get("base")
                if base is None:
                    if r.get("unlisted"):
                        unlisted.append(r["unlisted"])
                    continue
                if r.get("loopback_only"):
                    unlisted.append({**base, "reason": "端口仅绑定 127.0.0.1（局域网无法直接访问）", "available_ports": []})
                    continue
                bases.append({
                    "base": base,
                    "label_hidden": bool(r.get("label_hidden")),
                    "available_ports": r.get("available_ports") or [],
                })
                ov = ov_map.get(base["key"]) or {}
                if r.get("label_hidden") and ov.get("hidden") is not False:
                    # label-hidden（如 Pier 自身）且未显式取消隐藏 -> 不展示
                    unlisted.append({**base, "reason": "已通过标签排除", "available_ports": r.get("available_ports") or []})
                    continue
                svc = apply_overrides(dict(base), ov)
                if svc.get("hidden"):
                    unlisted.append({**svc, "reason": "已被隐藏", "available_ports": r.get("available_ports") or []})
                    continue
                discovered.append(svc)

            SCAN_BASES.clear()
            SCAN_BASES.extend(bases)

            # Sticky wall: keep previously discovered services on the wall if one scan timed out (mark online=False)
            running_names = {c.get("name") for c in candidates}
            discovered_cnames = {s.get("container_name") for s in discovered}
            for cname, prev in list(LAST_GOOD.items()):
                if cname in discovered_cnames or cname not in running_names:
                    continue
                ov = ov_map.get(cname) or {}
                if prev.get("hidden") or ov.get("hidden"):
                    continue
                kept = apply_overrides(dict(prev), ov)
                kept["online"] = False
                kept["latency"] = None
                discovered.append(kept)

            new_cache = {}
            for s in discovered:
                cn = s.get("container_name")
                if cn and not s.get("hidden"):
                    new_cache[cn] = s
            LAST_GOOD.clear()
            LAST_GOOD.update(new_cache)
            try:
                DATA_DIR.mkdir(parents=True, exist_ok=True)
                CACHE_PATH.write_text(json.dumps(list(LAST_GOOD.values()), ensure_ascii=False), encoding="utf-8")
            except Exception:
                pass

            state["services"] = discovered
            state["unlisted"] = unlisted
            state["last_error"] = scan_error
        except Exception as e:
            state["last_error"] = f"{type(e).__name__}: {e}"
        finally:
            if http_client is not None:
                await http_client.aclose()
            await dclient.aclose()
            state["scanning"] = False


async def run_scan_guarded() -> None:
    """带超时与异常兜底地执行一轮扫描，供后台定时与手动刷新共用。"""
    state["scanning"] = True
    try:
        await asyncio.wait_for(scan_once(), timeout=max(120.0, SCAN_INTERVAL * 2))
    except asyncio.TimeoutError:
        state["scanning"] = False
        state["last_error"] = "扫描超时（容器较多或端口无响应）"
    except Exception as e:
        state["scanning"] = False
        state["last_error"] = f"{type(e).__name__}: {e}"
    finally:
        state["scanning"] = False


async def scan_worker() -> None:
    """单后台任务：定时扫描 + 响应 schedule_scan() 的即时扫描请求。"""
    global _scan_event
    _scan_event = asyncio.Event()
    next_run = 0.0
    while True:
        timeout = max(0.0, next_run - time.monotonic())
        try:
            await asyncio.wait_for(_scan_event.wait(), timeout=timeout)
            _scan_event.clear()
        except asyncio.TimeoutError:
            pass
        next_run = time.monotonic() + SCAN_INTERVAL
        await run_scan_guarded()


def schedule_scan() -> bool:
    """请求尽快扫描（若已有扫描在跑则忽略）。返回是否已排期。"""
    if state.get("scanning"):
        return False
    state["scanning"] = True
    ev = _scan_event
    if ev is not None:
        ev.set()
        return True
    try:
        asyncio.get_running_loop().create_task(run_scan_guarded())
        return True
    except RuntimeError:
        return False


@asynccontextmanager
async def lifespan(app: FastAPI):
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ICONS_DIR.mkdir(parents=True, exist_ok=True)
    try:
        if CACHE_PATH.exists():
            cached = json.loads(CACHE_PATH.read_text(encoding="utf-8"))
            if isinstance(cached, list):
                for item in cached:
                    if isinstance(item, dict) and item.get("container_name"):
                        LAST_GOOD[item["container_name"]] = item
                state["services"] = list(LAST_GOOD.values())
    except Exception:
        pass
    task = asyncio.create_task(scan_worker())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="Pier Nav", lifespan=lifespan)
app.mount("/icons", StaticFiles(directory=str(DATA_DIR / "icons"), check_dir=False), name="icons")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR), check_dir=False), name="static")


def _login_page() -> str:
    return (
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>Pier · 需要访问口令</title><style>"
        "html,body{height:100%;margin:0;font-family:system-ui,-apple-system,'Segoe UI','PingFang SC','Microsoft YaHei',sans-serif;}"
        "body{display:flex;align-items:center;justify-content:center;background:linear-gradient(160deg,#eef3ff,#e6f7ff 55%,#f3ecff);}"
        "form{background:rgba(255,255,255,.82);backdrop-filter:blur(24px);border:1px solid rgba(255,255,255,.9);"
        "border-radius:22px;padding:30px 28px;width:min(360px,86vw);box-shadow:0 24px 60px -30px rgba(35,66,128,.45);}"
        "h1{margin:0 0 6px;font-size:20px;}p{margin:0 0 18px;font-size:13px;color:#647089;}"
        "input{width:100%;box-sizing:border-box;padding:11px 13px;border-radius:12px;border:1px solid #d5dcec;font-size:14px;outline:none;}"
        "input:focus{border-color:#3b82f6;box-shadow:0 0 0 3px rgba(59,130,246,.18);}"
        "button{margin-top:14px;width:100%;padding:11px;border:0;border-radius:12px;background:linear-gradient(135deg,#3b82f6,#22c1c3);"
        "color:#fff;font-size:14px;font-weight:600;cursor:pointer;}"
        "</style></head><body><form method=\"get\" action=\"/\">"
        "<h1>Pier 应用导航</h1><p>这个页面启用了访问口令（PIER_TOKEN），请输入后继续。</p>"
        "<input type=\"password\" name=\"token\" placeholder=\"访问口令\" autofocus autocomplete=\"off\">"
        "<button type=\"submit\">进入</button></form></body></html>"
    )


@app.middleware("http")
async def access_gate(request: Request, call_next):
    if not ACCESS_TOKEN:
        return await call_next(request)
    path = request.url.path
    if path == "/api/healthz":
        return await call_next(request)
    token = cookie = ""
    try:
        token = request.query_params.get("token") or ""
    except Exception:
        token = ""
    try:
        cookie = request.cookies.get("pier_token") or ""
    except Exception:
        cookie = ""
    ok = cookie == ACCESS_TOKEN or (token != "" and hmac.compare_digest(token, ACCESS_TOKEN))
    if not ok:
        if path.startswith("/api/"):
            return JSONResponse({"detail": "未授权：请先用 /?token=口令 打开页面"}, status_code=401)
        return HTMLResponse(_login_page(), status_code=401)
    if token and cookie != ACCESS_TOKEN and not path.startswith("/api/"):
        resp = RedirectResponse(url=path or "/", status_code=303)
        resp.set_cookie("pier_token", ACCESS_TOKEN, max_age=30 * 24 * 3600, httponly=True, samesite="lax")
        return resp
    return await call_next(request)


def detect_lan_host() -> str:
    global _auto_lan_host
    env = os.environ.get("LAN_HOST", "").strip()
    if env:
        return env
    if _auto_lan_host is not None:
        return _auto_lan_host
    ip = ""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            s.connect(("10.255.255.255", 1))
            ip = s.getsockname()[0] or ""
        finally:
            s.close()
    except Exception:
        ip = ""
    if ip.startswith("127.") or ip == "0.0.0.0":
        ip = ""
    _auto_lan_host = ip
    return ip


def is_ip_literal(host: str) -> bool:
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        return False


def parse_host_header(req: Request) -> str:
    host = (req.headers.get("host") or "").strip()
    if host.startswith("["):
        end = host.find("]")
        return host[1:end] if end > 0 else host
    if host.count(":") == 1:
        return host.split(":", 1)[0]
    return host


def host_for_url(host: str) -> str:
    h = (host or "").strip()
    if ":" in h and not h.startswith("["):
        return f"[{h}]"
    return h


def client_host_from_request(req: Request, cfg: dict[str, Any] | None = None) -> str:
    """决定卡片链接里的主机：是 IP 就直接用；是域名（如 fnConnect）则回退到设置/自动探测的局域网地址。"""
    host = parse_host_header(req)
    if host and is_ip_literal(host):
        return host
    settings = (cfg or {}).get("settings") or {}
    lan = _clean_lan_host(str(settings.get("lan_host") or ""))
    if lan:
        return lan
    auto = detect_lan_host()
    if auto:
        return auto
    return host or FALLBACK_HOST


def build_payload(req: Request) -> dict[str, Any]:
    cfg = load_config()
    chost = client_host_from_request(req, cfg)
    chart = host_for_url(chost)
    aliases = cfg.get("group_aliases") or {}
    group_order = cfg.get("group_order") or []

    services_out = []
    for s in state["services"]:
        item = dict(s)
        u = item.get("url") or ""
        if "{client_host}" in u:
            item["url"] = u.replace("{client_host}", chart)
        extras = []
        for ep in item.get("extra_ports") or []:
            extras.append({
                "port": ep["port"],
                "url": f"{ep.get('scheme', 'http')}://{chart}:{ep['port']}{ep.get('path', '/')}",
                "path": ep.get("path") or "/",
                "title": ep.get("title") or "",
            })
        item["extra_ports"] = extras
        item["raw_group"] = item["group"]
        item["group"] = aliases.get(item["group"], item["group"])
        services_out.append(item)

    for cl in cfg.get("custom_links") or []:
        gname = cl.get("group") or "自定义"
        services_out.append({
            "key": f"custom:{cl['id']}",
            "id": cl["id"],
            "name": cl.get("name") or "未命名",
            "container_name": "自定义入口",
            "image": "",
            "project": "",
            "raw_group": gname,
            "group": aliases.get(gname, gname),
            "url": cl.get("url") or "#",
            "custom_url": cl.get("url"),
            "port": None,
            "scheme": "http",
            "icon": cl.get("icon") or None,
            "title": "",
            "online": None,
            "latency": None,
            "state": "running",
            "status_text": "自定义入口",
            "health": "",
            "note": cl.get("note") or "",
            "extra_ports": [],
            "pinned": bool(cl.get("pinned", False)),
            "custom": True,
            "overridden": False,
        })

    svc_order = cfg.get("service_order") if isinstance(cfg.get("service_order"), list) else []
    svc_order_map = {k: i for i, k in enumerate(svc_order) if isinstance(k, str)}
    unknown_rank = len(svc_order_map) + 1
    services_out.sort(key=lambda x: (
        not x.get("pinned"),
        svc_order_map.get(x.get("key"), unknown_rank),
        x.get("name") or "",
    ))

    existing_groups = []
    for s in services_out:
        g = s.get("group") or "独立服务"
        if g not in existing_groups:
            existing_groups.append(g)
    groups_sorted = [g for g in group_order if g in existing_groups] + [
        g for g in sorted(existing_groups, key=lambda x: x.lower()) if g not in group_order
    ]

    unlisted_out = []
    for u in state["unlisted"]:
        u2 = dict(u)
        g = u2.get("group") or ""
        u2["group"] = aliases.get(g, g)
        unlisted_out.append(u2)

    return {
        "services": services_out,
        "unlisted": unlisted_out,
        "groups": groups_sorted,
        "config": {
            "services": cfg.get("services") or {},
            "group_aliases": aliases,
            "group_order": group_order,
            "service_order": cfg.get("service_order") or [],
            "settings": cfg.get("settings") or {},
            "custom_links": cfg.get("custom_links") or [],
        },
        "meta": {
            "last_scan": state["last_scan"],
            "scanning": state["scanning"],
            "stats": state["stats"],
            "last_error": state.get("last_error", ""),
            "config_error": state.get("config_error", ""),
            "version": APP_VERSION,
            "build": APP_BUILD,
            "client_host": chart,
            "lan_host": detect_lan_host(),
        },
    }


def reapply_inmemory(cfg: dict[str, Any]) -> None:
    """把最新的用户覆盖套用到最近一次扫描快照上，使改名/隐藏/置顶/恢复等操作立即生效。"""
    if not SCAN_BASES:
        return
    ov_map = cfg.get("services") or {}
    visible: list[dict[str, Any]] = []
    for item in SCAN_BASES:
        base = item["base"]
        ov = ov_map.get(base["key"]) or {}
        if item.get("label_hidden") and ov.get("hidden") is not False:
            continue
        svc = apply_overrides(dict(base), ov)
        if svc.get("hidden"):
            continue
        visible.append(svc)
    state["services"] = visible


def _body_dict(body: Any) -> dict[str, Any]:
    if not isinstance(body, dict):
        raise HTTPException(status_code=400, detail="请求格式不正确")
    return body


def sanitize_config(raw: dict[str, Any]) -> dict[str, Any]:
    """导入配置时的清洗：只接受已知结构，未知/畸形字段一律丢弃。"""
    out: dict[str, Any] = json.loads(json.dumps(DEFAULT_CONFIG))
    svc = raw.get("services")
    if isinstance(svc, dict):
        for k, v in svc.items():
            if not (isinstance(k, str) and k and isinstance(v, dict)):
                continue
            entry: dict[str, Any] = {}
            for f in ("alias", "group", "icon", "note"):
                if v.get(f) not in (None, ""):
                    entry[f] = str(v.get(f)).strip()[:200]
            if v.get("url"):
                nu = normalize_url(str(v["url"]))
                if nu:
                    entry["url"] = nu
            if v.get("hidden"):
                entry["hidden"] = True
            if v.get("pinned"):
                entry["pinned"] = True
            if entry:
                out["services"][k[:120]] = entry
    links = raw.get("custom_links")
    if isinstance(links, list):
        for cl in links:
            if not isinstance(cl, dict):
                continue
            name = str(cl.get("name") or "").strip()[:80]
            url = normalize_url(str(cl.get("url") or ""))
            if not name or not url:
                continue
            out["custom_links"].append({
                "id": str(cl.get("id") or hashlib.sha1(f"{name}{time.time()}".encode()).hexdigest()[:10])[:40],
                "name": name,
                "url": url,
                "group": str(cl.get("group") or "自定义").strip()[:60] or "自定义",
                "icon": str(cl.get("icon") or "").strip()[:300],
                "note": str(cl.get("note") or "").strip()[:200],
                "pinned": bool(cl.get("pinned", False)),
            })
    if isinstance(raw.get("group_aliases"), dict):
        out["group_aliases"] = {
            str(k).strip()[:60]: str(v).strip()[:60]
            for k, v in raw["group_aliases"].items()
            if str(k).strip() and str(v).strip()
        }
    for key in ("group_order", "service_order"):
        if isinstance(raw.get(key), list):
            out[key] = [str(x)[:120] for x in raw[key] if isinstance(x, str) and x][:500]
    st = raw.get("settings")
    if isinstance(st, dict):
        for key in SETTINGS_KEYS:
            if isinstance(st.get(key), str) and st.get(key):
                out["settings"][key] = st[key][:120]
    return out


@app.get("/api/healthz")
async def healthz():
    return {"ok": True, "last_scan": state["last_scan"], "scanning": state["scanning"], "version": APP_VERSION, "build": APP_BUILD}


@app.get("/api/data")
async def api_data(request: Request):
    return JSONResponse(build_payload(request), headers={"Cache-Control": "no-store"})


@app.post("/api/refresh")
async def api_refresh(request: Request, wait: int = 0):
    if wait:
        if not state.get("scanning"):
            state["scanning"] = True
            await run_scan_guarded()
    else:
        schedule_scan()
    return JSONResponse(build_payload(request), headers={"Cache-Control": "no-store"})


@app.put("/api/services/{key:path}")
async def api_update_service(key: str, request: Request):
    body = _body_dict(await request.json())
    cfg = load_config()
    entry = dict(cfg["services"].get(key) or {})
    for k in ("alias", "group", "icon", "note"):
        if k in body:
            entry[k] = str(body.get(k) or "").strip()[:200]
    if "url" in body:
        raw_url = str(body.get("url") or "").strip()
        norm = normalize_url(raw_url)
        if raw_url and not norm:
            raise HTTPException(status_code=400, detail="访问地址格式不正确，应类似 http://192.168.1.100:8080")
        entry["url"] = norm
    for k in ("hidden", "pinned"):
        if k in body:
            entry[k] = bool(body[k])
    has_value = any(entry.get(k) not in (None, "") for k in ("alias", "url", "group", "icon", "note")) or bool(entry.get("hidden")) or bool(entry.get("pinned"))
    if not has_value:
        cfg["services"].pop(key, None)
    else:
        cfg["services"][key] = entry
    save_config(cfg)
    reapply_inmemory(cfg)
    schedule_scan()
    return JSONResponse(build_payload(request), headers={"Cache-Control": "no-store"})


@app.delete("/api/services/{key:path}")
async def api_reset_service(key: str, request: Request):
    cfg = load_config()
    cfg["services"].pop(key, None)
    save_config(cfg)
    reapply_inmemory(cfg)
    schedule_scan()
    return JSONResponse(build_payload(request), headers={"Cache-Control": "no-store"})


@app.post("/api/custom-links")
async def api_save_custom_link(request: Request):
    body = _body_dict(await request.json())
    name = str(body.get("name") or "").strip()[:80]
    url = normalize_url(str(body.get("url") or ""))
    if not name or not url:
        raise HTTPException(status_code=400, detail="名称和有效地址不能为空（地址形如 http://192.168.1.1）")
    cfg = load_config()
    cid = str(body.get("id") or "") or hashlib.sha1(f"{name}{time.time()}".encode()).hexdigest()[:10]
    items = [x for x in (cfg.get("custom_links") or []) if x.get("id") != cid]
    items.append({
        "id": cid,
        "name": name,
        "url": url,
        "group": (str(body.get("group") or "自定义").strip() or "自定义")[:60],
        "icon": (str(body.get("icon") or "").strip())[:300],
        "note": (str(body.get("note") or "").strip())[:200],
        "pinned": bool(body.get("pinned", False)),
    })
    cfg["custom_links"] = items
    save_config(cfg)
    return JSONResponse(build_payload(request), headers={"Cache-Control": "no-store"})


@app.delete("/api/custom-links/{cid}")
async def api_delete_custom_link(cid: str, request: Request):
    cfg = load_config()
    cfg["custom_links"] = [x for x in (cfg.get("custom_links") or []) if x.get("id") != cid]
    save_config(cfg)
    return JSONResponse(build_payload(request), headers={"Cache-Control": "no-store"})


@app.post("/api/config")
async def api_update_config(request: Request):
    body = _body_dict(await request.json())
    cfg = load_config()
    if isinstance(body.get("group_aliases"), dict):
        cfg["group_aliases"] = {
            str(k).strip()[:60]: str(v).strip()[:60]
            for k, v in body["group_aliases"].items()
            if str(k).strip() and str(v).strip()
        }
    if isinstance(body.get("group_order"), list):
        cfg["group_order"] = [str(x)[:120] for x in body["group_order"] if isinstance(x, str) and x]
    if isinstance(body.get("service_order"), list):
        seen = set()
        cleaned = []
        for k in body["service_order"]:
            if isinstance(k, str) and k and k not in seen:
                seen.add(k)
                cleaned.append(k)
        cfg["service_order"] = cleaned
    settings = body.get("settings")
    if isinstance(settings, dict):
        for key in SETTINGS_KEYS:
            if key not in settings:
                continue
            val = settings[key]
            if not isinstance(val, str):
                continue
            if key == "lan_host":
                cfg["settings"]["lan_host"] = _clean_lan_host(val)
            else:
                cfg["settings"][key] = val.strip()[:120] or "独立服务"
    save_config(cfg)
    reapply_inmemory(cfg)
    schedule_scan()
    return JSONResponse(build_payload(request), headers={"Cache-Control": "no-store"})


@app.get("/api/config/export")
async def api_export_config():
    cfg = load_config()
    payload = json.dumps(cfg, ensure_ascii=False, indent=2)
    return Response(
        content=payload,
        media_type="application/json; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="pier-config.json"', "Cache-Control": "no-store"},
    )


@app.post("/api/config/import")
async def api_import_config(request: Request):
    body = _body_dict(await request.json())
    cfg = sanitize_config(body)
    save_config(cfg)
    reapply_inmemory(cfg)
    schedule_scan()
    return JSONResponse(build_payload(request), headers={"Cache-Control": "no-store"})


@app.get("/")
async def index():
    return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-cache"})
