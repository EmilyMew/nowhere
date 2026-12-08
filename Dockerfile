FROM python:3.12-slim AS build
WORKDIR /src
COPY pyproject.toml README.md LICENSE ./
COPY nowhere/ nowhere/
RUN pip wheel --no-cache-dir --wheel-dir /wheels .

FROM python:3.12-slim
RUN groupadd --gid 10001 nowhere && useradd --uid 10001 --gid 10001 --create-home nowhere \
    && install -d -o nowhere -g nowhere -m 0700 /data
COPY --from=build /wheels /wheels
RUN pip install --no-cache-dir --no-index --find-links=/wheels nowhere-mcp && rm -rf /wheels
ENV NOWHERE_REMOTE_HOME=/data PORT=8000
USER nowhere
WORKDIR /home/nowhere
EXPOSE 8000
HEALTHCHECK --interval=30s --timeout=8s --start-period=90s \
    CMD python -c "import os, urllib.request; urllib.request.urlopen('http://127.0.0.1:' + os.environ['PORT'] + '/healthz', timeout=6).close()"
CMD ["nowhere-http", "--host", "0.0.0.0"]
