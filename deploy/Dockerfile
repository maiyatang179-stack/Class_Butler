FROM python:3.12-slim

WORKDIR /app

COPY server/requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock gunicorn

COPY server/ ./

EXPOSE 8000
CMD ["gunicorn", "config.wsgi:application", "--bind", "0.0.0.0:8000"]