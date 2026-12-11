FROM python:3.12-slim
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MUSEUM_DATA_DIR=/data
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt && useradd --system --uid 10001 museum && mkdir /data && chown museum /data
COPY museum museum
COPY wsgi.py LICENSE ./
USER museum
EXPOSE 8088
CMD ["gunicorn","--bind","0.0.0.0:8088","--workers","2","--threads","3","--timeout","90","wsgi:app"]
