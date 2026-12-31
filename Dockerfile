FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/app/src

WORKDIR /app

COPY requirements.lock ./
RUN pip install --no-cache-dir -r requirements.lock

COPY src ./src
COPY db/init ./db/init
COPY fixtures ./fixtures
COPY instruction.md ./

EXPOSE 8080

CMD ["python3", "-B", "-m", "cli", "serve"]
