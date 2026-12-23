#!/usr/bin/env bash
# Развёртывание/обновление бота книжного клуба в Docker одной командой.
#
#   bash deploy/deploy.sh                 # .env в корне проекта; собрать и запустить
#   bash deploy/deploy.sh /path/to/.env   # взять готовый .env из другого места
#   bash deploy/deploy.sh --check-only    # только проверить окружение, не запускать
#   bash deploy/deploy.sh --no-check      # не запускать проверку окружения
#   bash deploy/deploy.sh --update        # git pull перед сборкой (обновить код)
#   bash deploy/deploy.sh --no-build      # не пересобирать образ (если он уже есть)
#
# Что делает: проверяет docker/docker compose, находит/копирует .env в корень
# проекта (chmod 600), проверяет обязательные переменные, собирает образ, гоняет
# deploy/check_env.py внутри образа, запускает контейнер и показывает статус/логи.
# Данные лежат в Docker-томе bookzone-data и при повторном запуске сохраняются.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

ENV_SRC=""
CHECK_ONLY=0
NO_CHECK=0
DO_UPDATE=0
NO_BUILD=0

for arg in "$@"; do
  case "$arg" in
    --check-only) CHECK_ONLY=1 ;;
    --no-check) NO_CHECK=1 ;;
    --update) DO_UPDATE=1 ;;
    --no-build) NO_BUILD=1 ;;
    -h|--help)
      sed -n '2,14p' "$0" | sed 's/^# \{0,1\}//'
      exit 0 ;;
    -*) echo "Неизвестный ключ: $arg" >&2; exit 2 ;;
    *)
      ENV_SRC="$arg" ;;
  esac
done

say()  { printf '%s\n' "$*"; }
step() { printf '\n▶ %s\n' "$*"; }
die()  { printf '❌ %s\n' "$*" >&2; exit 1; }

# --- 1. Docker ---------------------------------------------------------------
step "Проверка Docker"
command -v docker >/dev/null 2>&1 || die "Docker не установлен. См. VM_DEPLOY_DOCKER.md, раздел 1 (установка Docker)."
docker compose version >/dev/null 2>&1 || die "Нет плагина 'docker compose'. Установите Docker Engine + plugin (см. VM_DEPLOY_DOCKER.md)."
if ! docker info >/dev/null 2>&1; then
  die "Нет доступа к Docker daemon. Проверьте, что служба запущена, и что пользователь в группе docker (после usermod перелогиньтесь)."
fi
say "Docker и docker compose на месте."

# --- 2. Обновление кода (опционально) ---------------------------------------
if [ "$DO_UPDATE" = "1" ]; then
  step "Обновление кода (git pull)"
  git rev-parse --is-inside-work-tree >/dev/null 2>&1 || die "--update: это не git-репозиторий."
  git pull --ff-only || die "git pull не удался (есть локальные изменения?)."
fi

# --- 3. .env -----------------------------------------------------------------
step "Проверка .env"
if [ -n "$ENV_SRC" ]; then
  [ -f "$ENV_SRC" ] || die "Файл .env не найден: $ENV_SRC"
  cp -f "$ENV_SRC" "$ROOT/.env"
  chmod 600 "$ROOT/.env"
  say "Скопирован .env из $ENV_SRC -> $ROOT/.env"
fi
ENV_FILE="$ROOT/.env"
if [ ! -f "$ENV_FILE" ]; then
  die "Нет файла $ENV_FILE. Положите его в корень проекта или запустите: bash deploy/setup_env.sh .  (или: bash deploy/deploy.sh /path/to/.env)"
fi
chmod 600 "$ENV_FILE" 2>/dev/null || true
say ".env найден: $ENV_FILE"

env_value() {  # значение ключа из .env (без окружающих кавычек)
  grep -E "^[[:space:]]*$1=" "$ENV_FILE" | tail -n 1 | cut -d= -f2- \
    | sed -e 's/^"\(.*\)"$/\1/' -e "s/^'\(.*\)'\$/\1/"
}

missing=""
for key in BOT_TOKEN GROUP_CHAT_ID GIGACHAT_CREDENTIALS; do
  val="$(env_value "$key" || true)"
  if [ -z "$val" ]; then missing="$missing $key"; fi
done
if [ -n "$missing" ]; then
  die "В .env не заполнены обязательные переменные:$missing"
fi
tok="$(env_value BOT_TOKEN || true)"
if ! printf '%s' "$tok" | grep -Eq '^[0-9]+:[A-Za-z0-9_-]{20,}$'; then
  die "BOT_TOKEN в .env не похож на токен от @BotFather (формат 123456789:AA…)."
fi
gid="$(env_value GROUP_CHAT_ID || true)"
if ! printf '%s' "$gid" | grep -Eq '^-[0-9]+$'; then
  die "GROUP_CHAT_ID в .env должен быть отрицательным числом (например -1001234567890)."
fi
say "Обязательные переменные заполнены."

# --- 4. Сборка образа ----------------------------------------------------------
BUILD_FLAG="--build"
if [ "$NO_BUILD" = "1" ]; then BUILD_FLAG=""; fi

# --- 5. Проверка окружения внутри образа -------------------------------------
if [ "$CHECK_ONLY" = "1" ] || [ "$NO_CHECK" != "1" ]; then
  step "Сборка образа и проверка окружения (deploy/check_env.py)"
  if docker compose run --rm --no-deps $BUILD_FLAG bot python deploy/check_env.py; then
    say "Проверка окружения пройдена."
  else
    if [ "$CHECK_ONLY" = "1" ]; then
      die "Проверка окружения не прошла — смотрите строки ❌ выше."
    fi
    say "⚠️  Проверка окружения не прошла (строки ❌ выше)."
    say "    Если бот уже запущен с тем же токеном, 409 Conflict в getUpdates — это нормально."
    say "    Чтобы всё же запустить контейнер, выполните: bash deploy/deploy.sh --no-check"
    die "Останавливаюсь до запуска."
  fi
fi
if [ "$CHECK_ONLY" = "1" ]; then
  say "Готово (режим --check-only: контейнер не запускался)."
  exit 0
fi

# --- 6. Запуск контейнера ------------------------------------------------------
step "Запуск контейнера"
docker compose up -d $BUILD_FLAG

# --- 7. Статус и логи ----------------------------------------------------------
step "Статус"
docker compose ps
sleep 3
logs="$(docker compose logs --no-color --tail 40 2>&1 || true)"
if printf '%s\n' "$logs" | grep -qiE 'TelegramUnauthorizedError|Unauthorized'; then
  printf '%s\n' "$logs" | tail -n 20 >&2
  die "Telegram не принял BOT_TOKEN — проверьте его в .env и запустите повторно."
fi
if printf '%s\n' "$logs" | grep -qiE '409.*Conflict|Conflict.*terminated by other'; then
  say "⚠️  В логах 409 Conflict: с этим BOT_TOKEN уже работает другой экземпляр бота."
  say "    Остановите его (на этом ПК или у владельца) и выполните: docker compose restart"
fi
printf '%s\n' "$logs" | tail -n 15

say ""
say "✅ Контейнер bookzone-bot запущен."
say "   Логи:      docker compose logs -f"
say "   Перезапуск: docker compose restart"
say "   Остановка:  docker compose stop"
say "   Обновление: bash deploy/deploy.sh --update  (или git pull && bash deploy/deploy.sh)"
say "   Проверка:   bash deploy/deploy.sh --check-only"
