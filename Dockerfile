FROM python:3.13-slim

RUN apt-get update \
    && apt-get install -y --no-install-recommends ffmpeg \
    && rm -rf /var/lib/apt/lists/*

COPY pyproject.toml README.md /src/
COPY aoidos /src/aoidos
RUN pip install --no-cache-dir "/src[app]" && rm -rf /src

# 568 is the "apps" user on TrueNAS. A new volume takes over this folder's owner.
RUN mkdir /data && chown 568:568 /data
USER 568:568
VOLUME /data
ENV XDG_CACHE_HOME=/data/cache HOME=/data PYTHONUNBUFFERED=1

EXPOSE 8080
HEALTHCHECK --start-period=30s CMD ["python", "-c", \
    "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8080/api/books', timeout=5)"]
CMD ["aoidos-app", "--host", "0.0.0.0", "--port", "8080", "--data", "/data"]
