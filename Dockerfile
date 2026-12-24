# Бот книжного клуба (bot2.py) в Docker. Контекст сборки — корень проекта book.zone.bot:
#   docker build -t bookzone-bot .
# Запуск через compose (см. docker-compose.yml, настройки — в .env рядом):
#   docker compose up -d --build
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    DATA_DIR=/data

WORKDIR /app

# Зависимости отдельным слоем: пересобираются только при изменении requirements.txt
COPY requirements.txt .
RUN pip install -r requirements.txt

# Код бота и сертификат GigaChat
COPY bot2.py config.py runtime.py texts.py formatters.py keyboards.py utils.py \
     storage.py voting.py settings.py gigachat_meta.py book_links.py genres.py ./
COPY bot_handlers ./bot_handlers
COPY certs ./certs
COPY deploy/check_env.py deploy/check_env.py

# Непривилегированный пользователь; данные (bookzone.db) — в /data
RUN useradd --create-home --uid 1000 bookzone \
    && mkdir -p /data \
    && chown -R bookzone:bookzone /data /app
USER bookzone

VOLUME ["/data"]

CMD ["python", "bot2.py"]
