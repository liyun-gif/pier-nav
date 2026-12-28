# Pier 飞牛 FPK 应用包（源工程）

- 应用名：`pier.nav`（桌面显示：Pier 应用导航）
- 通过飞牛 `docker-project` 资源托管 `pier-nav` 容器（host 网络，端口 3390）
- 桌面 Web 入口由 `app/ui/config` 声明：安装后飞牛桌面出现 Pier 图标，并可被 fnConnect 远程访问
- `app/docker/docker-compose.yaml` 里的挂载路径默认写成 `/vol1/1000/pier-nav/...`（`/vol1/1000` 是飞牛第一个用户的存储根）。**如果你把代码放在别的位置，记得同步改这里。**

## 目录里有什么

```
manifest                     应用名、版本、服务端口、桌面入口声明
config/privilege             运行身份
config/resource              docker-project 资源声明（指向 app/docker）
app/docker/docker-compose.yaml  容器编排
app/ui/config                桌面图标与启动入口
app/ui/images/               桌面图标（64 / 256）
cmd/                         应用中心生命周期脚本（start / stop / status）
ICON.PNG / ICON_256.PNG      应用中心图标
```

## 打包（在飞牛 SSH 上执行）

`fnpack` 只在飞牛系统里可用，所以打包要在 NAS 上做：

```bash
# 1. 把本仓库的 fnos-fpk/ 目录传到 NAS，例如 /vol1/1000/fnos-fpk
# 2. 准备好运行目录（compose 里挂载的路径）
sudo mkdir -p /vol1/1000/pier-nav/{app,static,data}
sudo cp -r app/main.py app/__init__.py /vol1/1000/pier-nav/app/
sudo cp -r static/*      /vol1/1000/pier-nav/static/
sudo cp requirements.txt /vol1/1000/pier-nav/

# 3. 打包
cd /vol1/1000/fnos-fpk && fnpack build      # 产物：pier.nav.fpk
```

## 安装 / 升级

```bash
sudo appcenter-cli install-fpk -v 1 /vol1/1000/fnos-fpk/pier.nav.fpk
```

同 appname 已安装时 `install-fpk` 会跳过，需要先卸载（`/vol1/1000/pier-nav/data` 里的配置不受影响）：

```bash
sudo appcenter-cli stop pier.nav && sudo appcenter-cli uninstall pier.nav
sudo appcenter-cli install-fpk -v 1 /vol1/1000/fnos-fpk/pier.nav.fpk
```

## 只更新代码（不重打包）

`app/` 和 `static/` 是只读挂进容器的，覆盖文件后重启应用即可：

```bash
sudo appcenter-cli stop pier.nav && sudo appcenter-cli start pier.nav
```

> 别用 `docker restart pier-nav`：容器由应用中心托管，直接重启会让应用中心状态失同步（桌面图标消失）；已经发生的话，`stop` + `start` 一次即可恢复。

## Python 依赖

compose 里优先用宿主机预置的依赖目录（`/vol1/1000/pier-nav/pydeps` 挂到 `/pydeps`）。没有预置时，容器启动会自动 `pip install` 一次到容器内（需要容器能访问 PyPI 或镜像站；重建容器后需要再装一次）。想一次性预置：

```bash
docker run --rm -v /vol1/1000/pier-nav:/w python:3.12-slim \
  sh -c 'pip install --no-cache-dir -t /w/pydeps -r /w/requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple'
```