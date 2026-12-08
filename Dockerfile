FROM node:20-alpine AS frontend-build

WORKDIR /frontend

RUN corepack enable && corepack prepare yarn@1.22.22 --activate

COPY frontend/package.json frontend/yarn.lock ./
RUN yarn install --frozen-lockfile --non-interactive

COPY frontend/ ./

ARG REACT_APP_BACKEND_URL=""
ENV REACT_APP_BACKEND_URL=${REACT_APP_BACKEND_URL}

RUN yarn build

FROM python:3.12-alpine AS runtime

RUN apk add --no-cache apache2-utils nginx openssl supervisor

WORKDIR /app

COPY backend/requirements-live.txt ./
RUN pip install --no-cache-dir -r requirements-live.txt

COPY backend/agent_script.py backend/credential_store.py backend/docker_utils.py backend/domain_monitor.py backend/file_store.py backend/gcp_inventory.py backend/live_server.py backend/site_checks.py backend/tracker.js ./
COPY --from=frontend-build /frontend/build /usr/share/nginx/html
COPY frontend/nginx.conf /etc/nginx/http.d/default.conf
COPY supervisord.conf /etc/supervisor/conf.d/monitor1.conf
COPY docker-entrypoint.sh /usr/local/bin/docker-entrypoint.sh
RUN chmod 755 /usr/local/bin/docker-entrypoint.sh

EXPOSE 80 443

HEALTHCHECK --interval=30s --timeout=5s --start-period=15s --retries=3 \
  CMD python -c "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8001/api/health', timeout=3).read()"

ENTRYPOINT ["/usr/local/bin/docker-entrypoint.sh"]
CMD ["supervisord", "-n", "-c", "/etc/supervisor/conf.d/monitor1.conf"]
