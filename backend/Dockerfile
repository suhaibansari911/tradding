FROM python:3.12-slim
WORKDIR /app
COPY backend/requirements.txt /app/backend/requirements.txt
RUN python -m pip install --no-cache-dir -r backend/requirements.txt \
    && useradd --create-home --uid 10001 gold \
    && mkdir /state && chown gold:gold /state
COPY backend /app/backend
USER gold
ENV GOLD_SQLITE_PATH=/state/gold.sqlite3 PYTHONDONTWRITEBYTECODE=1
EXPOSE 8870
CMD ["uvicorn", "backend.app.main:app", "--host", "0.0.0.0", "--port", "8870", "--no-access-log"]
