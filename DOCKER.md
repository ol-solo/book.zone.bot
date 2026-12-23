# 🐳 Запуск бота в Docker

Проект `book.zone.bot` — самодостаточный: код бота и Docker-файлы лежат в одной папке (корень проекта).

| Файл | Назначение |
|---|---|
| `Dockerfile` | образ: Python 3.11 + зависимости + код бота (`bot2.py` и модули) |
| `.dockerignore` | что не попадает в контекст сборки (`.env`, данные, логи) |
| `docker-compose.yml` | сервис `bot`: контейнер `bookzone-bot`, том `bookzone-data` |
| `.env` | настройки (токены; создаётся `setup_env.sh`, в git не попадает) |

Контекст сборки — корень проекта (`build.context: .` в compose), поэтому `Dockerfile`
копирует `bot2.py`, модули, `certs/` и `deploy/check_env.py` из этой же папки.

## Что нужно

- Docker Engine 23+ (BuildKit, нужен для `.dockerignore`) и плагин `docker compose`.
- Файл `.env` рядом с `docker-compose.yml` (создаётся в быстром старте ниже; он же `env_file` сервиса).
- Тот же `BOT_TOKEN` не должен быть запущен где-то ещё (локальный бот или systemd-служба) — иначе `409 Conflict`.

## Быстрый старт

Все команды — из корня `book.zone.bot`:

```bash
bash deploy/setup_env.sh .                  # один раз: создаст .env (секреты не отображаются)
bash deploy/deploy.sh                       # собрать образ, проверить окружение и запустить
docker compose logs -f                      # «Бот запущен...», «Run polling...»
```

Или всё одной командой (если `.env` уже заполнен в другом месте):

```bash
bash deploy/deploy.sh /path/to/.env         # скопирует его в корень, проверит, соберёт и запустит
```

Ключи `deploy/deploy.sh`: `--check-only` (только проверка, без запуска), `--no-check`
(запуск без проверки), `--update` (`git pull` перед сборкой), `--no-build` (не пересобирать образ).
Скрипт сам проверяет обязательные переменные `.env`, права файла (600) и доступность Docker.

Собрать образ без compose: `docker build -t bookzone-bot .`

Остановить / перезапустить / обновить:

```bash
docker compose stop
docker compose restart
docker compose down        # контейнер удалится, том с данными останется
git pull && docker compose up -d --build   # обновить код
```

## Проверка окружения внутри контейнера

```bash
docker compose run --rm --no-deps bot python deploy/check_env.py
```

`deploy/check_env.py` читает настройки из переменных окружения (как их передаёт `env_file`) и
учитывает `DATA_DIR=/data`; ничего не отправляет в группу и не меняет данные.
`409 Conflict` в строке `getUpdates` означает, что бот с этим токеном уже запущен (включая сам
запущенный контейнер — тогда это нормально).

## Данные и бэкап

- В контейнере `DATA_DIR=/data`; туда пишется `bookzone.db` (SQLite: книги, голосования, настройки топиков).
  `books.xlsx` в `/data` — только разовый импорт при первом запуске (если базы ещё нет) и файл экспорта (`/export` в боте).
  Текущую библиотеку в любой момент можно выгрузить в Excel командой `/export` и загрузить обратно
  (или из CSV/Excel) — админ присылает файл боту в личку; см. README, раздел «Технические особенности».
- Том `bookzone-data` создаётся при первом запуске и сохраняется при `docker compose down` и пересборке.
- Бот работает под непривилегированным пользователем `bookzone` (uid 1000).
- Скопировать данные с ПК в том (контейнер должен быть запущен):

  ```bash
  # база (если переносите с ПК); можно вместо неё положить books.xlsx — он импортируется при старте
  docker compose cp bookzone.db bot:/data/bookzone.db
  # docker compose cp может создать файлы с владельцем root (особенно в Docker Desktop):
  # возвращаем владельца боту, иначе он не сможет перезаписать bookzone.db
  docker compose exec -u 0 bot chown -R bookzone:bookzone /data
  docker compose restart
  ```

- Забрать данные обратно: `docker compose cp bot:/data/bookzone.db ./bookzone.db`
  (или выгрузить книги в Excel из бота: команда `/export` в личке с ботом).
- Бэкап тома: `docker run --rm -v bookzone-data:/data -v "$PWD":/backup alpine tar czf /backup/bookzone-data.tgz -C /data .`
- Восстановить из бэкапа: `docker run --rm -v bookzone-data:/data -v "$PWD":/backup alpine sh -c 'tar xzf /backup/bookzone-data.tgz -C /data && chown -R 1000:1000 /data'`.

## Частые вопросы

| Вопрос | Ответ |
|---|---|
| Где `.env`? | В корне `book.zone.bot`, рядом с `docker-compose.yml`; в образ он **не копируется** (`.dockerignore`), передаётся как `env_file`. |
| Как поменять `.env`? | Отредактируйте `.env` (или `bash deploy/setup_env.sh .`) и выполните `docker compose up -d` (пересоздаст контейнер). |
| Контейнер перезапускается сам? | Да, `restart: unless-stopped` — после падения и после перезагрузки ВМ (если включён Docker). |
| Как зайти внутрь? | `docker compose exec bot sh` (образ на `python:3.11-slim`). |
| Где логи? | `docker compose logs -f`; драйвер json-file, ротация 10 МБ × 3. |
| Нужно ли ставить systemd-службу? | Нет, `restart: unless-stopped` её заменяет. Не запускайте одновременно `install.sh` (systemd) и контейнер с одним токеном. |
| Как удалить всё? | `docker compose down -v` (с томом данных!) и `docker rmi bookzone-bot:latest`. |
