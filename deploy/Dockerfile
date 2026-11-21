FROM python:3.12-slim

WORKDIR /app

COPY server/pyproject.toml ./
RUN pip install --no-cache-dir "django>=5.2,<5.3" "psycopg[binary]>=3.2" gunicorn

COPY server/ ./

EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000"]