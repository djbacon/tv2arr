FROM python:3.14-slim
LABEL org.opencontainers.image.title="tv2arr"

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt \
    && useradd --uid 10001 --no-create-home tv2arr \
    && install -d -m 0700 -o tv2arr -g tv2arr /data
COPY tv2arr ./tv2arr
COPY VERSION ./
RUN python -c "from pathlib import Path; from tv2arr import __version__; assert Path('VERSION').read_text().strip() == f'v{__version__}', 'VERSION and tv2arr.__version__ must match'"

USER 10001
EXPOSE 8080
CMD ["gunicorn", "--no-control-socket", "--bind", "0.0.0.0:8080", "--workers", "1", "--threads", "4", "tv2arr.wsgi:app"]
