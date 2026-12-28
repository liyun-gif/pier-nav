FROM python:3.12-slim

# Clear daemon-injected loopback proxy inside build & runtime
ENV HTTP_PROXY="" HTTPS_PROXY="" http_proxy="" https_proxy="" NO_PROXY="*"
ENV PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    PORT=8080

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -i https://pypi.tuna.tsinghua.edu.cn/simple -r requirements.txt \
    || pip install --no-cache-dir -r requirements.txt

COPY app ./app
COPY static ./static

# 运行期可通过 -e PORT=3390 改端口；从 fnConnect 域名访问时如果自动探测不到局域网 IP，
# 再设置 -e LAN_HOST=192.168.x.x（也可以在页面「设置 → 外观主题 → 局域网访问地址」里填）
EXPOSE 8080

HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
  CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:%s/api/healthz' % os.environ.get('PORT', '8080'), timeout=3)"

CMD ["sh", "-c", "exec uvicorn app.main:app --host 0.0.0.0 --port ${PORT:-8080}"]