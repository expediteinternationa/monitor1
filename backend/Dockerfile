FROM python:3.12-slim

WORKDIR /app

COPY requirements-live.txt ./
RUN pip install --no-cache-dir -r requirements-live.txt

COPY docker_utils.py domain_monitor.py file_store.py gcp_inventory.py live_server.py site_checks.py tracker.js ./

EXPOSE 8001

CMD ["uvicorn", "live_server:app", "--host", "0.0.0.0", "--port", "8001"]
