<div align="center">

<img src="static/pier-icon-256.png" width="92" alt="Pier logo" />

# Pier · 飞牛 fnOS Docker 应用导航

**零依赖的 Docker 应用卡片墙：自动发现正在运行的网页容器，并以飞牛应用中心（FPK）原生应用的方式安装。**

[简体中文](README.md) · [English](README.en.md) · [Releases](../../releases)

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE) ![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-blue) ![no database](https://img.shields.io/badge/no-database-green) ![fnOS App Center](https://img.shields.io/badge/fnOS-FPK-orange)

</div>

![Pier 主界面](docs/images/screenshot-desktop.png)

## 为什么做这个

导航页类产品已经很多（Heimdall / Homer / Homarr / Flare / Sun-Panel），但在**飞牛 fnOS** 上有两个具体痛点没人管：

1. 想要「应用中心装的应用」体验：桌面图标、随系统启停、能被 fnConnect 远程打开——通用导航页只能当普通容器跑。
2. 飞牛上大量容器是 `network_mode: host` 跑的，**没有 Docker 端口映射可读**，通用工具基本发现不了。

Pier 就是为这两件事写的。

| | Pier | 通用导航页 |
|---|---|---|
| FPK 一键安装（桌面图标 / 随系统自启 / 应用中心托管） | 支持 | 基本没有 |
| 通过 fnConnect 域名打开时卡片链接仍然正确 | 支持（`lan_host` 回退） | 不支持 |
| 自动发现 host 网络容器 | 支持（镜像 `ExposedPorts` + `PORT` 类环境变量） | 通常不支持 |
| 一个容器多个网页端口 | 卡片上直接给可点小标签 | 少见 |
| 外部数据库 / 账号体系 / 统计上报 / CDN 资源 | 全无 | 常见 |
| 网站图标 | 抓一次存本地，不依赖第三方图标 API | 常走外部服务 |

## 功能

- **自动发现 + 记忆**：只读调用 Docker API，探测端口是否真的返回网页，抓 `<title>` 和 favicon。某次探测超时只会把状态点变黄，不会把卡片撤下。
- **飞牛原生打包**：`fnos-fpk/` 是应用中心包源工程，装完桌面就有图标，容器生命周期交给应用中心。
- **fnConnect 友好**：卡片地址按访问 `Host` 生成；用 fnConnect 域名访问时自动回退到局域网地址（设置里可填，或用 `LAN_HOST`、自动探测）。
- **多端口卡片**：同一容器的其他网页端口显示成 `8091 管理台` 这样的小标签，可直接点；重复端口自动去重，超过 2 个折叠成 `+N`。
- **不用改配置文件就能整理**：拖动排序、置顶、隐藏、改名、改分组、单卡片自定义入口、非容器服务的手动入口、分组改名/排序、按组分区（可一键折叠）、搜索（`/` 聚焦）。
- **卡片右键菜单**：打开、复制链接、编辑、上移一位、下移一位、置顶、隐藏——触屏和键盘也能用。
- **四套毛玻璃主题**（2 浅 2 深）、卡片宽度 200–400px、横向/宫格布局，偏好存在浏览器本地。
- **配置安全**：每次保存留 `config.json.bak`；`config.json` 损坏时另存为 `config.json.corrupt-<时间戳>` 并在页面提示，不会静默覆盖；设置里可导出/导入 JSON。
- **可选访问口令**：设置 `PIER_TOKEN` 后需要 `?token=口令` 打开（会写 cookie）。
- 移动端适配（500–1920px 实测）。

## 图集

| 深海琉璃（深色） | 按组分区视图 |
|---|---|
| ![dark](docs/images/screenshot-dark.png) | ![groups](docs/images/screenshot-group-view.png) |
| 宫格布局 | 卡片右键菜单（上移 / 下移 / 置顶 / 隐藏） |
| ![grid](docs/images/screenshot-grid.png) | ![ctx](docs/images/screenshot-ctx.png) |
| 手机 500px | 编辑卡片 |
| ![mobile](docs/images/screenshot-mobile.png) | ![edit](docs/images/screenshot-edit.png) |

## 安装

### 飞牛 fnOS（推荐）

1. 从 [Releases](../../releases) 下载 `pier.nav.fpk`
2. 飞牛 **应用中心 → 本地安装 / 手动安装安装包**，或命令行：

   ```bash
   sudo appcenter-cli install-fpk -v 1 /path/to/pier.nav.fpk
   ```

3. 点桌面的 Pier 图标，或直接访问 `http://<NAS 局域网 IP>:3390`

FPK 用 `python:3.12-slim` 起容器、走 host 网络、代码读 `/vol1/1000/pier-nav/`。想自己打包看 `fnos-fpk/README.md`。

> 已经装过同 appname 时 `install-fpk` 会跳过升级，需要先 `stop` + `uninstall` 再装；`/vol1/1000/pier-nav/data` 里的配置不受影响。

### 普通 Docker / docker-compose

```bash
git clone https://github.com/<你的账号>/pier-nav.git
cd pier-nav
docker compose up -d --build      # host 网络，端口 3390
```

不想 clone 仓库，直接拉现成镜像（GHCR，amd64 / arm64）：

```bash
docker pull ghcr.io/liyun-gif/pier-nav:v2.1.0
docker run -d --name pier-nav --network host \
  -v /var/run/docker.sock:/var/run/docker.sock:ro \
  -v ./data:/data \
  -e PORT=3390 \
  ghcr.io/liyun-gif/pier-nav:v2.1.0
```

不用 host 网络的话，把探测地址指向宿主机（bridge 网络下把 `-e PROBE_HOST=host.docker.internal` 加上，并按需改 `-p`）：

```bash
docker run -d --name pier-nav -p 3390:3390 \
  -v /var/run/docker.sock:/var/run/docker.sock:ro \
  -v ./data:/data \
  -e PROBE_HOST=host.docker.internal \
  ghcr.io/liyun-gif/pier-nav:v2.1.0
```

## 用 label 精确控制某个容器（可选，不配也能自动识别）

| label | 作用 |
|---|---|
| `pier.name` | 卡片标题 |
| `pier.group` | 分组名 |
| `pier.url` | 强制指定跳转地址（比如反代域名） |
| `pier.port` | 强制指定主端口——**host 网络容器猜不到端口时就用它** |
| `pier.icon` | 自定义图标 URL |
| `pier.desc` | 卡片副标题 |
| `pier.hide=true` | 不上墙 |

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `PORT` | 镜像 8080 / compose 3390 | 监听端口 |
| `DATA_DIR` | `/data` | 配置、图标缓存、扫描缓存 |
| `DOCKER_SOCK` | `/var/run/docker.sock` | Docker socket 路径 |
| `DOCKER_API_URL` | 空 | 改用 TCP 方式访问 Docker API（如 `http://127.0.0.1:2375`），设置后不读 socket |
| `PROBE_HOST` | `127.0.0.1` | 探测网页时连接的主机（bridge 网络下改成宿主机地址） |
| `SCAN_INTERVAL` | `60` | 扫描间隔（秒） |
| `LAN_HOST` | 空 | 生成卡片链接用的局域网地址（fnConnect 场景） |
| `PIER_TOKEN` | 空 | 可选访问口令 |
| `FALLBACK_HOST` | `127.0.0.1` | 最后一层兜底：Host 不是 IP、没填 lan_host/LAN_HOST、自动探测也失败时才用到 |
| `PIER_BUILD` | 代码内置 | 构建号，显示在 `/api/healthz` 与「设置 → 关于」，用来确认 NAS 上跑的是哪一版 |

## 工作原理与端口识别规则

1. 优先用 `pier.port` 标签指定的端口。
2. 否则读 Docker 端口映射（`HostPort`），多个映射时挑最像网页的那个。
3. `network_mode: host` 的容器没有端口映射：读镜像 `ExposedPorts` 和常见端口环境变量（`PORT`、`WEB_PORT`、`HTTP_PORT`、`SERVER_PORT`、`LISTEN_PORT`、`APP_PORT`、`UI_PORT`、`NAV_PORT`）；还猜不到就落到「设置 → 未展示服务」，可手工填端口加进来。
4. 只绑 `127.0.0.1` 的容器探测不到（容器里的 127.0.0.1 是它自己）：让服务监听 `0.0.0.0`，或反代出来再用 `pier.url` 指定。
5. 返回 401 / 403 / 407 的端口也算网页入口（很多管理台先弹登录框，没标题也能识别）。
6. 数据库、缓存、SSH、VNC 等非 Web 端口会被过滤；同一容器 80/443 指向同一页面时只保留一个标签。
7. 单个容器解析出错只影响它自己，其余照常刷新，错误显示在页面横幅和 `/api/healthz`。

## 安全说明

- 对 Docker API **只发 GET**，不会启动 / 停止 / 重建 / 删除任何容器。
- 但**挂载 `docker.sock` 本身就等价于宿主机 root**，即使调用方很规矩。请把 Pier 放在局域网 / VPN / fnConnect 后面，不要把 3390 直接映射到公网。
- 没有账号体系、没有统计上报、没有外部资源。`PIER_TOKEN` 是共享口令，不是身份认证，别当强安全边界用。
- 漏洞报告方式见 [SECURITY.md](SECURITY.md)。

## 接口

| 接口 | 用途 |
|---|---|
| `GET /api/healthz` | 存活检查（`version` / `scanning` / `last_scan`） |
| `GET /api/data` | 页面渲染所需的全部数据 |
| `POST /api/refresh` | 触发后台扫描并立即返回；`?wait=1` 等本轮扫完 |
| `PUT` / `DELETE` `/api/services/{key}` | 覆盖 / 恢复单个卡片 |
| `POST` / `DELETE` `/api/custom-links[/{id}]` | 自定义入口 |
| `POST /api/config` | 分组、排序、`lan_host`、默认分组名 |
| `GET /api/config/export` · `POST /api/config/import` | 配置导出 / 导入 |

## 开发与测试

```bash
python -m pip install -r requirements.txt
python -m unittest discover -s tests -v          # 18 个用例，只用标准库
uvicorn app.main:app --host 0.0.0.0 --port 3390  # 本地跑（需要能读到 Docker）
```

目录：`app/main.py`（后端，故意保持单文件）、`static/index.html`（前端单文件）、`tests/test_main.py`（纯逻辑测试，自带 FastAPI/httpx 最小 stub）、`fnos-fpk/`（飞牛应用包源工程）。

## 排错

| 现象 | 处理 |
|---|---|
| 卡片链接变成 fnConnect 域名 | 设置 → 外观主题 → 填局域网访问地址（或设 `LAN_HOST`） |
| host 网络容器没上墙 | 给它加 `pier.port=8096`（正确的端口） |
| 容器只监听 127.0.0.1 | 改成监听 0.0.0.0，或反代后用 `pier.url` |
| 登录页没有标题也想要 | 已经会收录（401/403/407 视为网页入口） |
| 一个卡片都没有 | `curl http://127.0.0.1:3390/api/healthz` 看 `last_error`，检查 socket 挂载 |
| 不确定 NAS 上跑的是哪一版 | 设置 → 外观主题 → 底部「关于」看 build 号，或 `curl -s http://127.0.0.1:3390/api/healthz` |
| 应用中心状态异常 / 桌面图标消失 | `sudo appcenter-cli stop pier.nav && sudo appcenter-cli start pier.nav`（别用 `docker restart`） |

## 已知限制

- 默认无鉴权（可选 `PIER_TOKEN`）；只适合放在可信网络里。
- 只识别 HTTP(S) 网页类服务，纯 TCP 服务不会上墙。
- 后端/前端刻意各一个文件：方便「拷进 NAS 重启即生效」，不打算拆成框架式工程。

## 许可

[MIT](LICENSE)