# Contract Relay на MCG server

Издатель `contract-relay-publisher` раз в минуту читает состояние и последние строки журнала локального Ingest через Docker. При работающем контейнере он добавляет CPU и приблизительное использование памяти из `docker stats`. Он атомарно записывает сводку в `/run/contract-relay-observation/status.json`. В сводке есть только статусы, подтверждённые журналом отметки времени и счётчики. Системная служба издателя работает без сетевого доступа. [Локальная диагностика](../docs/development/contract-relay-monitoring.md)

`contract-relay-manager` выполняет исходящие запросы к API Timeweb по HTTPS с проверкой сертификата и имени сервера. У службы нет доступа к Docker и файлам Steam-клиента. Менеджер посылает heartbeat примерно раз в минуту. При сбое он хранит один недоставленный heartbeat в `/var/lib/contract-relay-manager/delivery.json` и повторяет отправку с увеличивающейся задержкой и случайным разбросом. Указанный сервером `Retry-After` соблюдается. После 23 часов отчёт заменяется новым.

Сигнал об исчерпании квоты относится к наблюдаемой записи журнала. Остаток квоты, срок её восстановления, состояние Steam-сессии и время проверки контракта требуют отдельных наблюдений. Publisher передаёт только сводку. Веб-сессия Steam для автоподключения настраивается отдельно и остаётся на MCG.

## Подготовка без запуска

Нужны Linux, systemd 247 или новее, `/usr/bin/python3` версии 3.11 или новее, Git, Docker Compose v2 и локальный Docker Engine на `/var/run/docker.sock`. Системное время должно быть синхронизировано. С MCG server нужен доступ к домену сайта по HTTPS. Входящий порт и правила переадресации для Relay не нужны. [Документация systemd](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html)

Оператор фиксирует **полный хеш проверенного коммита** с этой реализацией. Из корня его Git-репозитория он подготавливает релиз. Эта команда устанавливает файлы по пути с хешем и не запускает службы.

```bash
release_sha='<полный хеш проверенного коммита>'
sudo bash relay/deploy.sh stage "$release_sha"
```

Создайте `/etc/contract-relay-manager/config` с владельцем `root`, правами `0600` и следующим содержимым. Домен замените на адрес своего сайта. Для узла только с правом heartbeat добавьте `RELAY_MANAGER_FLAGS=--heartbeat-only`.

```ini
RELAY_API_ORIGIN=https://contracts.example.org
RELAY_INGEST_CONTAINER=contract-relay-ingest
```

При первой установке создайте файл `/etc/contract-relay-manager/token` на MCG server. В примере `mcg` должен совпасть с именем узла на Timeweb. Команда пишет файл с правами `0600` без перевода строки и печатает SHA-256 для регистрации узла. Если файл уже существует, команда завершится без перезаписи. Сам токен хранится на MCG server. На Timeweb для регистрации передаётся только SHA-256.

```bash
sudo python3 - /etc/contract-relay-manager/token <<'PY'
import hashlib
import os
import secrets
import sys

token = ('mcg.' + secrets.token_urlsafe(32)).encode('ascii')
descriptor = os.open(sys.argv[1], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(descriptor, 'wb') as handle:
    handle.write(token)
print(hashlib.sha256(token).hexdigest())
PY
```

Подготовьте пустой список ручных наблюдений с владельцем `root` и правами `0600`. Если файл уже существует, сохраните его содержимое.

```bash
sudo sh -c 'set -C; umask 077; printf "%s\n" "{\"observations\":[]}" > /etc/contract-relay-manager/friend-observations.json'
```

## Запуск и проверка

После регистрации узла и включения API оператор активирует проверенный релиз. Сохраните прежний хеш из `readlink /opt/contract-relay-manager/current`, если это обновление. Перед запуском скрипт проверяет существующие `/opt/contract-relay/compose.yaml` и `/opt/contract-relay/compose.production.yaml` командой `docker compose config --quiet --no-env-resolution`. Compose применяет обычные настройки проекта из `.env`, пропускает `env_file` сервисов и ничего не выводит оператору. Запуск затрагивает только службы Relay. Скрипт проверяет их состояние и свежесть локальной сводки. При временной недоступности Timeweb менеджер продолжает попытки доставки. [Документация Docker Compose](https://docs.docker.com/reference/cli/docker/compose/config/)

```bash
sudo bash relay/deploy.sh activate "$release_sha"
systemctl is-active contract-relay-manager.service contract-relay-publisher.timer
sudo journalctl -u contract-relay-manager.service -u contract-relay-publisher.service -n 30 --no-pager
```

Сверьте локальную сводку с тем, что показывает админка сайта. При проверке учитывайте время приёма heartbeat, время наблюдения Ingest и состояние самого контейнера. `running` в сводке подтверждает процесс в Docker. Свежий heartbeat подтверждает доставку отчёта. Так можно понять, на каком этапе возник сбой.

### Health API (без бота)

`GET /api/internal/relay/v1/health` возвращает состояние только своего узла по существующему Bearer-токену Relay. Ответ не кешируется и не обновляет heartbeat. Проверяются включение интеграции, HTTPS в production, действительность токена и общий лимит запросов узла. Не передавайте этот токен стороннему мониторингу: он также допускает разрешённые записи данного узла.

Ответ HTTP 200 означает доступность Timeweb API и успешную авторизацию, а не исправность Ingest. В JSON разделены `timeweb`, `manager`, `ingest` и `scheduler`. При наличии отчёта менеджера добавляется отдельный блок `steam_community`. При неизвестном или устаревшем наблюдении текущие состояния Ingest/Scheduler возвращаются как `unknown`, время последнего наблюдения сохраняется. `no_tasks`, `shadow` и исчерпание квоты сами по себе не доказывают неисправность. При ошибке HTTP или сети внешний наблюдатель должен отличать недоступность Timeweb от отсутствия свежего heartbeat MCG. Ответ не содержит идентификаторов участников, задач, истории, токенов или счётчиков квот. Для обзора других узлов используйте существующую авторизованную админку.

Для проверки Community с локальным ключом узла выполните на MCG следующий запрос. Ключ читается из его защищённого файла.

```bash
cd /opt/contract-relay-manager/current
sudo /usr/bin/python3 -E -s -B - <<'PY'
import json
from pathlib import Path
from relay.protocol import RelayClient, RequestFailed

client = RelayClient("https://deadlock-contracts.online", Path("/etc/contract-relay-manager/token"))
try:
    result = client.request("/health")
except RequestFailed as error:
    raise SystemExit(f"Relay Health API: {error.status or 'transport error'}") from None
print(json.dumps(result.get("steam_community"), indent=2))
PY
```

## Ручная проверка дружбы

Для узла с правом записи оператор вручную сверяет выбранного участника в Steam. Идентификатор добровольного подключения (`connection_id`) берётся из админки. Сохраните сведения в `/etc/contract-relay-manager/friend-observations.json` с владельцем `root`, правами `0600` и реальным временем проверки по UTC. Одна запись на подключение, максимум 100 за раз. Не переносите отметку на новое подключение после отзыва согласия.

```json
{
  "observations": [
    {
      "connection_id": "00000000-0000-4000-8000-000000000001",
      "observed_at": "2026-11-27T08:30:00Z",
      "state": "connected"
    }
  ]
}
```

Допустимые значения `state` — `connected`, `disconnected`, `unknown`, `error`. После замены файла перезапустите только `contract-relay-manager.service`, чтобы systemd обновил его копию. На следующем цикле менеджер запросит текущие согласия и отправит ручные наблюдения только по совпадающим подключениям. Он пропускает наблюдения старше 23 часов и ограничивает один поиск 20 страницами. При ошибке чтения или поиска админка получит код события. Оператор принимает обычные заявки вручную в официальном интерфейсе Steam.

## Автоматическая сверка через Steam Web API

После согласованного обновления API Timeweb до миграции `0032` или новее оператор может отдельно включить сверку на MCG. Для этого нужен разрешённый к использованию ключ Steam Web API и доступный этому ключу список друзей служебного аккаунта Relay. Для закрытого списка Steam документирует ответ HTTP 401. [GetFriendList](https://partner.steamgames.com/doc/webapi/ISteamUser#GetFriendList) · [Правила Steam Web API](https://steamcommunity.com/dev/apiterms)

1. Сохраните ключ в `/etc/contract-relay-manager/steam-web-api-key` с владельцем `root` и правами `0600`. Подключите его в дополнении systemd для службы:

   ```ini
   [Service]
   LoadCredential=steam-web-api-key:/etc/contract-relay-manager/steam-web-api-key
   ```

2. Добавьте `--steam-id64 <SteamID64 служебного аккаунта Relay>` к `RELAY_MANAGER_FLAGS` в файле `/etc/contract-relay-manager/config`. Для узла нужны права на запись наблюдений. Флаг `--heartbeat-only` отключает сверку.
3. После разрешения на изменение служб перечитайте настройки systemd и перезапустите менеджер. В админке проверьте источник наблюдения Steam и его время на тестовом подключении.

Менеджер выполняет максимум одну сверку в час и соблюдает более долгий `Retry-After`. Он отправляет Timeweb только состояние, время, источник и идентификатор текущего согласия. При 401, ограничении частоты, ошибке сети или неполном ответе в heartbeat попадает код `friendship_sync_failed`. Действующие наблюдения не заменяются ошибкой и стареют по обычным правилам. Чтобы отключить сверку, достаточно убрать флаг и перезапустить только менеджер. Web API не занимает GC-сессию и использует свой ключ, который остаётся на MCG.

## Автоподключение и сбор матчей участников

Для этого режима нужны проверенный Timeweb с миграцией `0035`, узел с правом записи дружбы и выделенный Steam-аккаунт Relay. Менеджер читает список отношений непосредственно через Steam Community (`/textfilter/ajaxgetfriendslist`) и принимает только одобренные входящие заявки. Это веб-сессия без второго входа в Steam Client или Game Coordinator. До эксплуатации нужно согласовать использование автоматизации с Valve и проверить эти интерфейсы на выделенном тестовом аккаунте. [Условия Steam, раздел 4](https://store.steampowered.com/subscriber_agreement/#4) · [Формат списка Steam](https://github.com/SteamDatabase/Protobufs/blob/master/webui/service_friendslist.proto)

1. Подготовьте образ Ingest из зафиксированной версии исходного проекта. Патч применяется с проверкой к ревизии `d8d51587253c25e09368010d959e7618e0f7a345`. Хранилище Steam и журнал квот Ingest при обновлении остаются на прежних томах.

   ```bash
   relay_source="$PWD"
   upstream_revision=d8d51587253c25e09368010d959e7618e0f7a345
   git clone --no-checkout https://github.com/deadlock-api/deadlock-api-ingest.git relay-ingest-build
   git -C relay-ingest-build checkout --detach "$upstream_revision"
   git -C relay-ingest-build apply --check "$relay_source/relay/ingest/participants.patch"
   git -C relay-ingest-build apply "$relay_source/relay/ingest/participants.patch"
   docker build -t contract-relay-ingest:"$upstream_revision" relay-ingest-build
   ```

   [Исходный код Ingest и лицензия MIT](https://github.com/deadlock-api/deadlock-api-ingest/tree/d8d51587253c25e09368010d959e7618e0f7a345)

2. На MCG создайте системную группу `contract-relay-collector` и [установите браузерную cookie](#срок-веб-сессии-steam-и-ручное-восстановление). Менеджер отправляет её только в Steam Community. Steam Community использует недокументированный интерфейс списка отношений, поэтому доступность и полноту ответа нужно проверить на выделенном аккаунте. При ошибке Steam менеджер удаляет допуск и очередь сбора. Ни одна опубликованная запись допуска не переживает срок cookie. Подключите файл к `contract-relay-manager.service` через дополнение systemd.

   ```ini
   [Service]
   Group=contract-relay-collector
   RuntimeDirectory=contract-relay-collector
   RuntimeDirectoryMode=0750
   RuntimeDirectoryPreserve=yes
   LoadCredential=steam-login-secure:/etc/contract-relay-manager/steam-login-secure
   ```

   Добавьте к `RELAY_MANAGER_FLAGS` параметры `--steam-auto-enrollment --steam-id64 <SteamID64 Relay> --collector-allowlist /run/contract-relay-collector/participants.json`. Этот режим использует веб-сессию вместо отдельной почасовой сверки по ключу Web API.

3. После согласованного обновления сайта и менеджера укажите новый образ в имеющемся Compose MCG. Пример для сервиса с именем `ingest`:

   ```yaml
   services:
     ingest:
       image: contract-relay-ingest:d8d51587253c25e09368010d959e7618e0f7a345
       environment:
         RELAY_COLLECTOR_ALLOWLIST: /run/contract-relay-collector/participants.json
       volumes:
         - /run/contract-relay-collector:/run/contract-relay-collector:ro
   ```

   Если контейнер работает от непривилегированного пользователя, добавьте в `group_add` числовой GID группы. Монтируйте каталог целиком, чтобы Ingest видел атомарную замену файла.

4. Для проверки включите `CONTRACT_RELAY_AUTO_ENROLLMENT_ENABLED` на Timeweb. Проверьте один зарегистрированный аккаунт, один незарегистрированный и отключение через профиль. У зарегистрированного дождитесь реальной дружбы, источника `steam_session` в админке и обработки его матча после очередного цикла Ingest. Проверьте, что незарегистрированная заявка осталась входящей, а отключённый игрок исчез из списка сбора. Для теста недоступности остановите менеджер в тестовой среде и убедитесь, что по истечении двух минут Ingest приостанавливает сбор через GC.

Менеджер запускает цикл примерно раз в минуту. За цикл он проверяет до 10 заявок и делает до трёх попыток приёма. Недоступность Steam или Timeweb приостанавливает сбор и отражается в админке. Ingest проверяет список перед запросами истории и метаданных. В этом режиме общая очередь отключена, а расписание поиска, действующие квоты Ingest и фоновая проверка сайта продолжают работать по своим правилам.

## Smart Match Scheduler

Для обновления используются три режима Ingest. `legacy` сохраняет сбор по свежему списку допущенных друзей. `shadow` читает тот же список и очередь контрактов, проверяет сохранённые данные API и показывает расчётные решения. В `shadow` Ingest приостанавливает локальный сбор через Steam GC. `active` включает фактическое планирование. В каждом режиме Relay общая очередь Ingest выключена.

Сначала обновите [Timeweb](../DEPLOYMENT_NOTES.md#contract-relay-scheduler-на-timeweb), затем MCG. GHCR-образ появляется после проверенной сборки в `main`. В итогах задания **Ingest / publish verified digest** скопируйте полный адрес образа с `@sha256:`. Для сборки и тестов используется закреплённая ревизия Ingest. Если пакет приватный, Docker на MCG нужен доступ на чтение образа. Токен пакета хранится отдельно от Steam и Relay. [Исходники Ingest](https://github.com/deadlock-api/deadlock-api-ingest/tree/d8d51587253c25e09368010d959e7618e0f7a345) · [Документация GHCR](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)

### Обновление MCG и запуск shadow

Работайте в Bash с доступом к локальному Docker Engine. Укажите полный коммит того же доверенного запуска CI и полный адрес образа из его итогов. Команды используют существующие Compose-файлы и сервис `ingest`.

```bash
set -euo pipefail
read -rp 'Коммит проекта из запуска CI: ' release_sha
read -rp 'Полный адрес образа GHCR с digest: ' RELAY_INGEST_IMAGE
[[ $release_sha =~ ^[a-f0-9]{40}$ ]]
[[ $RELAY_INGEST_IMAGE =~ ^ghcr\.io/saitwors/deadlock-contracts-relay-ingest@sha256:[a-f0-9]{64}$ ]]
export RELAY_INGEST_IMAGE
cd "$HOME/dc-relay-src"
git fetch origin main
git merge-base --is-ancestor "$release_sha" origin/main
previous_manager=$(basename "$(readlink -f /opt/contract-relay-manager/current)")
sudo bash relay/deploy.sh stage "$release_sha"
release="/opt/contract-relay-manager/releases/$release_sha"
cd /opt/contract-relay

base=(docker compose -f compose.yaml -f compose.production.yaml -f compose.collector.yaml)
old_container=$("${base[@]}" ps -q ingest)
[[ -n $old_container ]]
old_image=$(docker inspect --format '{{.Image}}' "$old_container")
RELAY_INGEST_USER=$(docker exec "$old_container" sh -ec 'printf "%s:%s" "$(id -u)" "$(id -g)"')
RELAY_INGEST_HOME=$(docker exec "$old_container" sh -ec 'printf "%s" "$HOME"')
[[ $RELAY_INGEST_USER =~ ^[1-9][0-9]*:[0-9]+$ && $RELAY_INGEST_HOME = /* ]]
export RELAY_INGEST_USER RELAY_INGEST_HOME
if ! docker pull --platform linux/amd64 "$RELAY_INGEST_IMAGE"; then
  read -rp 'Имя GitHub с доступом к приватному пакету: ' ghcr_user
  read -rsp 'Токен classic с read:packages: ' ghcr_token
  printf '\n'
  printf '%s' "$ghcr_token" | docker login ghcr.io --username "$ghcr_user" --password-stdin
  unset ghcr_token
  docker pull --platform linux/amd64 "$RELAY_INGEST_IMAGE"
fi
[[ $(docker image inspect --format '{{index .Config.Labels "org.opencontainers.image.revision"}}' "$RELAY_INGEST_IMAGE") == "$release_sha" ]]

sudo install -d -m 0755 -o "${RELAY_INGEST_USER%:*}" -g "${RELAY_INGEST_USER#*:}" /var/lib/contract-relay-scheduler
manager_config=/etc/contract-relay-manager/config
manager_backup=$(sudo mktemp /etc/contract-relay-manager/config.before-scheduler.XXXXXXXX)
sudo install -m 0600 "$manager_config" "$manager_backup"
sudoedit "$manager_config"
```

В существующем `RELAY_MANAGER_FLAGS` допишите `--scheduler-queue /run/contract-relay-collector/queue.json`. Сохраните флаги автоподключения, SteamID64 и файл участников. Сохраните выведенные следующим блоком пути для отката вместе с коммитом предыдущего менеджера и ID образа.

```bash
printf 'Manager release: %s\nManager config backup: %s\nPrevious image ID: %s\n' \
  "$previous_manager" "$manager_backup" "$old_image"
sudo bash "$release/relay/deploy.sh" activate "$release_sha"
for second in {1..120}; do
  if sudo test -s /run/contract-relay-collector/participants.json \
    && sudo test -s /run/contract-relay-collector/queue.json; then
    break
  fi
  sleep 1
done
sudo test -s /run/contract-relay-collector/participants.json
sudo test -s /run/contract-relay-collector/queue.json

scheduled=("${base[@]}" -f "$release/relay/ingest/compose.scheduler.yaml")
export RELAY_SCHEDULER_MODE=shadow
"${scheduled[@]}" config --quiet
journal=$(docker exec "$old_container" sh -ec '
  realpath -e "${XDG_DATA_HOME:-$HOME/.local/share}/deadlock-api-ingest/gc-quota.json"
')
docker inspect --format '{{json .Mounts}}' "$old_container" | python3 -c '
import json, sys
from pathlib import PurePosixPath
target = PurePosixPath(sys.argv[1])
assert any(m["Type"] in ("bind", "volume") and m["RW"] and target.is_relative_to(m["Destination"])
           for m in json.load(sys.stdin)), "existing journal is outside the persistent mounts"
' "$journal"
"${scheduled[@]}" run --rm --no-deps --pull never --entrypoint /bin/sh ingest -ec '
  state="${XDG_DATA_HOME:-$HOME/.local/share}/deadlock-api-ingest/gc-quota.json"
  test "$(realpath -e "$state")" = "$1"
  test -s "$state" && test -w "$state" && test -w "$(dirname "$state")"
  test -r "$RELAY_COLLECTOR_ALLOWLIST" && test -r "$RELAY_COLLECTOR_QUEUE"
  test -w "$(dirname "$RELAY_SCHEDULER_STATUS")"
' sh "$journal"
"${base[@]}" stop ingest
"${scheduled[@]}" up -d --no-deps --force-recreate --pull never --no-build ingest
"${scheduled[@]}" ps ingest
sudo systemctl is-active contract-relay-manager.service contract-relay-publisher.timer
```

Если очередь ещё отсутствует, проверьте состояние менеджера и повторите две проверки файлов перед заменой Ingest. Убедитесь, что в фактической команде запущенного контейнера есть `--no-memory`. В админке проверьте режим `shadow`, свежесть очереди, расчётные решения и отсутствие новых расходов Steam GC. Проверьте отозванное согласие и игрока без подписанного контракта, совместный матч, очереди обеих категорий и отдельные фактические и расчётные счётчики.

Перезапуск контейнера использует его сохранённый режим. При последующем пересоздании используйте все четыре Compose-файла, тот же закреплённый образ и сохранённые значения `RELAY_INGEST_USER`, `RELAY_INGEST_HOME` и `RELAY_SCHEDULER_MODE`. Если прежний журнал потерян, восстановите его из подтверждённого состояния с учётом всех последующих расходов перед включением active.

### Восстановление Ingest после перезагрузки (опционально)

Каталог `/run/contract-relay-collector` находится в tmpfs. Docker может попытаться поднять Ingest раньше, чем systemd создаст каталог менеджера. Отдельная oneshot-служба делает одну попытку запуска уже существующего остановленного контейнера после Docker и менеджера. Она не пересоздаёт контейнер, не меняет режим, образ, квоты, тома или Steam-сессию и не запускает другие контейнеры. Уже работающий или перезапускающийся контейнер оставляет без изменений.

После активации проверенного релиза менеджера выполните предварительную проверку на MCG. Она не запускает и не останавливает контейнеры.

```bash
cd /opt/contract-relay-manager/current
sudo env -u DOCKER_CONTEXT -u DOCKER_HOST /usr/bin/python3 -E -s -B -m relay.recovery --check-only
sudo install -m 0644 relay/systemd/contract-relay-recovery.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable contract-relay-recovery.service
```

При `DynamicUser=yes` и `RuntimeDirectoryPreserve=yes` systemd может создать `/run/contract-relay-collector` как ссылку на `/run/private/contract-relay-collector`. Это штатная конфигурация: preflight принимает только этот вариант с защищёнными каталогами и read-only bind-mount. Не заменяйте ссылку обычным каталогом и не отключайте DynamicUser ради проверки.

Продолжайте только при `preflight_ok`. Для нестандартного имени контейнера передайте `--container` при проверке и установите `Environment=RELAY_INGEST_CONTAINER=...` через systemd drop-in. После очередной плановой перезагрузки проверьте `systemctl status contract-relay-recovery.service`, `journalctl -u contract-relay-recovery.service -b`, статус Ingest и свежесть heartbeat. `start_requested` означает принятие Docker-команды, а не успешную авторизацию Steam или наличие матчей. При отказе сначала разберите код ошибки; не удаляйте журнал квот. Служба не ждёт свежих участников: сам Ingest проверяет срок допуска и блокирует GC при отсутствии свежих данных.

Служба не устанавливается и не включается автоматически. При обновлении установите unit из нового релиза повторно. Перед намеренной остановкой Ingest или откатом на прежний релиз отключите её командой `sudo systemctl disable --now contract-relay-recovery.service`. Отключение oneshot не останавливает Ingest; штатную политику Docker restart необходимо учитывать отдельно. Служба использует привилегированный локальный Docker socket, поэтому её код и unit должны оставаться доступными на запись только администратору. Она не является watchdog и не повторяет попытки при поздней сетевой готовности или повреждённой конфигурации.

### Активация и откат

После проверки shadow и согласования допустимости автоматизации запустите Ingest в `active`. При необходимости задайте меньшие эффективные лимиты через `RELAY_HISTORY_LIMIT` и `RELAY_METADATA_LIMIT`. Синхронизируйте часы MCG. Перед переключением убедитесь, что сохранён прежний журнал `gc-quota.json` на постоянном томе.

```bash
export RELAY_SCHEDULER_MODE=active
"${scheduled[@]}" config --quiet
"${scheduled[@]}" up -d --no-deps --force-recreate --pull never --no-build ingest
"${scheduled[@]}" ps ingest
```

Быстрая остановка Steam GC с сохранением наблюдений выполняется теми же командами с `RELAY_SCHEDULER_MODE=shadow`. Возврат к прежнему поведению на том же образе выполняется с `RELAY_SCHEDULER_MODE=legacy`, который учитывает сохранённую блокировку Steam. Для полного отката дождитесь окончания показанных в админке блокировок обоих типов, затем остановите Ingest, восстановите предыдущий образ через прежние Compose-файлы и верните менеджер и его конфигурацию. Если время блокировки неизвестно, оставьте сбор приостановленным полные 24 часа. Используйте актуальный журнал расходов с постоянного тома. Восстановление старой копии после новых запросов может скрыть расход квоты.

```bash
old_ref=$("${base[@]}" config --format json | python3 -c 'import json,sys; print(json.load(sys.stdin)["services"]["ingest"]["image"])')
[[ $(docker image inspect --format '{{.Id}}' "$old_ref") == "$old_image" ]]
"${scheduled[@]}" stop ingest
sudo install -m 0600 "$manager_backup" "$manager_config"
sudo bash "$release/relay/deploy.sh" rollback "$previous_manager"
"${base[@]}" config --quiet
"${base[@]}" up -d --no-deps --force-recreate --pull never --no-build ingest
"${base[@]}" ps ingest
```

После отката проверьте новый heartbeat, свежесть файла участников и журналы Ingest. Сохраните том Steam, том данных Ingest и каталог состояний менеджера при любом переключении. Участие существующего друга активируется из профиля, где он может дать явное согласие для текущей дружбы.

## Откат и остановка

Для отката укажите полный хеш предыдущего подготовленного релиза. Путь к состоянию доставки и файлы конфигурации остаются прежними. После отката проверьте heartbeat в админке.

При откате автоподключения выключите флаг на Timeweb и уберите параметры `--steam-auto-enrollment` и `--collector-allowlist` перед запуском прежнего менеджера. Ingest с включённым фильтром приостановит сбор через GC после истечения срока последнего списка.

```bash
sudo bash relay/deploy.sh rollback '<полный хеш предыдущего подготовленного релиза>'
```

Если это был первый запуск, остановка выполняется отдельно. При компрометации токена оператор также отзывает доступ узла на Timeweb.

```bash
sudo systemctl disable --now contract-relay-manager.service contract-relay-publisher.timer
sudo systemctl stop contract-relay-publisher.service
```

## Ротация токена

Выполните команду генерации с тем же именем узла, указав `/etc/contract-relay-manager/token.next` вместо `/etc/contract-relay-manager/token`. Установите на Timeweb новый SHA-256 с нужными правами узла. Затем атомарно замените старый файл и перезапустите менеджер. Повторный запуск Ingest не требуется. После ротации проверьте новый heartbeat на сайте.

```bash
sudo mv -Tf /etc/contract-relay-manager/token.next /etc/contract-relay-manager/token
sudo systemctl restart contract-relay-manager.service
```

## Срок веб-сессии Steam и ручное восстановление

Менеджер сохраняет результат последней попытки в `/var/lib/contract-relay-manager/steam-session.json`. `observed_at` указывает время чтения статуса cookie. `relationship_checked_at` содержит время ответа Steam, а `last_confirmed_at` сохраняет последнее подтверждение. `expires_at` содержит срок из cookie в секундах Unix. Состояние `expiring` появляется за 24 часа. `missing`, `invalid`, `unavailable` и `expired` описывают локальный файл. При `invalid` поле `reason` содержит код `account_mismatch`, `invalid_format` или `invalid_audience`. Поле `relationship_check` отдельно показывает результат запроса к Steam Community. `confirmed` означает, что получен полный список. Steam HTTP 401 и 403 отмечаются как `rejected`. При сетевой ошибке, ограничении частоты или неполном ответе результат будет `unavailable`. При проверке файла учитываются заявленные в cookie аккаунт, тип доступа и срок. Доступ подтверждает сам Steam Community.

Установленный `steamLoginSecure` даёт доступ к Steam Community. Подтверждённого способа автономно продлить сессию из этой cookie нет. Для выпуска новой cookie с помощью сторонней библиотеки нужен отдельный действующий WebBrowser refresh token. Ingest использует сохранённый SteamClient refresh token в собственном томе. Ручное обновление браузерной cookie не требует входа в клиент Steam, перезапуска Ingest или изменения тома. [Авторизация Ingest](https://github.com/deadlock-api/deadlock-api-ingest/blob/d8d51587253c25e09368010d959e7618e0f7a345/src/gc/auth.rs) · [WebBrowser refresh token](https://github.com/DoctorMcKay/node-steam-session#getwebcookies)

1. Войдите на `steamcommunity.com` в браузере под выделенным аккаунтом Relay. Подтвердите вход через Steam Guard, если Steam его запросит. Возьмите только значение cookie `steamLoginSecure`. [Steam Guard](https://help.steampowered.com/en/faqs/view/7EFD-3CAE-64D3-1C31)
2. Из каталога проверенного релиза укажите SteamID64 того же аккаунта и вставьте cookie в скрытый запрос. Команда проверяет её без доступа к сети и атомарно заменяет файл с правами `0600`. При ошибке проверки действующий файл сохраняется. Команда печатает только результат локальной проверки и срок.

   ```bash
   cd /opt/contract-relay-manager/current
   sudo /usr/bin/python3 -E -s -B -m relay.session install --steam-id64 '<SteamID64 Relay>'
   ```

3. После успешной установки перезапустите только менеджер. systemd загружает новую копию файла при запуске. Прочитайте статус после следующей попытки и проверьте `relationship_check: confirmed`. Если Steam запросил паузу между попытками, дождитесь указанного времени. [systemd LoadCredential](https://www.freedesktop.org/software/systemd/man/latest/systemd.exec.html#LoadCredential=)

   ```bash
   sudo systemctl restart contract-relay-manager.service
   sudo cat /var/lib/contract-relay-manager/steam-session.json
   ```

Для отката установки повторите `relay.session install` с прежней cookie, если она ещё действует, и перезапустите только менеджер. Если прежней действующей cookie нет, получите новую вручную по шагам выше. При ошибке проверки перезапуск не нужен.

Для проверки уже сохранённого credential офлайн используйте `relay.session check --steam-id64 '<SteamID64 Relay>'` с тем же вызовом Python. Пока браузерный доступ восстанавливается, оператор может [вручную сверять дружбу](#ручная-проверка-дружбы). Для этого запустите менеджер без флагов автоматического подключения и путей коллектора и очереди. Ручная проверка обновляет запись о дружбе на сайте. Планировщик продолжит сбор после восстановления автоматического режима и появления свежего подтверждённого допуска.

Проверки без подключения к Steam или сайту можно запустить из корня репозитория командой `python3 -m unittest discover -s relay -p 'test_*.py'`.

### Обновление через админку и SSH

Оператору нужны право управления узлом в админке, доверенное SSH-подключение к MCG и доступ к sudo на этом хосте. Проверьте ключ хоста заранее. На MCG должна работать служба с `--steam-auto-enrollment` и одним `--steam-id64`. Для установки помощника из проверенного релиза выполните на MCG от имени SSH-пользователя в корне репозитория

```bash
install -d -m 700 ~/.local/share/contract-relay
install -m 600 relay/portal.py ~/.local/share/contract-relay/portal.py
```

1. Войдите в Steam Community под выделенным аккаунтом. Откройте **Админка → Contract Relay → Steam Community → Обновить cookie Steam**. Панель доступна при ручном обновлении и включённом узле.
2. Укажите свой SSH-псевдоним или `user@host`. Скопируйте команду подключения до копирования cookie. Запустите её на том же доверенном компьютере, где открыт браузер. Команда создаёт временный SSH-туннель через локальный порт 17461 к приватному Unix-сокету на MCG. Вводите пароль sudo только в терминале.
3. Дождитесь `READY`. Во вкладке Relay поставьте отметку и откройте локальную форму. Проверьте адрес `127.0.0.1:17461` и совпадение шести цифр с терминалом. При ошибке SSH, занятом порте, несовпадении кода или завершении процесса закройте форму. Используйте доверенный браузер без записи форм и синхронизации буфера обмена.
4. Вставьте только значение `steamLoginSecure` в скрытое поле локальной формы и нажмите «Проверить в Steam». Очистите буфер обмена. MCG проверит аккаунт, назначение и срок, затем покажет новый срок действия в терминале. Проверьте срок и подтвердите установку словом `YES`. Менеджер запросит полный список друзей перед заменой. Дождитесь результата в терминале. При отказе Steam или отмене сохранится прежний файл. Если установка прошла, но перезапуск не удался, перезапустите только менеджер командой из инструкции выше.
5. Закройте форму. Дождитесь двух циклов, обновите данные узла. Проверьте свежие отметки времени, подтверждение дружбы и статус планировщика. `no_tasks` означает отсутствие подходящих задач. Доставку нового матча проверяйте после игры с действующим контрактом.

Форма принимает одну отправку в течение пяти минут. Веб-приложение на Timeweb не получает cookie. Для ввода используется отдельное окно, открытое через локальный SSH-туннель. Не используйте этот способ на системах с записью ввода sudo или недоверенными локальными пользователями. На MCG нет постоянно работающего HTTP-сервиса формы. Помощник использует установленный в `/opt/contract-relay-manager/current` модуль `relay.session`. При недоступности формы используйте терминальный способ выше.

### Условия для автоматического обновления

Автоматическое обновление cookie выключено. В этой версии нет подключённого провайдера Steam, команды входа или таймера обновления. Проверки с синтетическим провайдером выполняются только в unit-тестах. До согласования с Valve используйте ручную установку. [Steam Subscriber Agreement, раздел 4.C](https://store.steampowered.com/subscriber_agreement/#4)

После согласования оператору понадобится отдельный WebBrowser refresh token, полученный при интерактивном входе с подтверждением Steam Guard. Хранить его можно только на MCG в закрытом каталоге root (каталог `0700`, файл `0600`). Пароль, секрет Steam Guard и одноразовые коды хранить не нужно. `getWebCookies()` документирует выпуск веб-cookie из действующего refresh token. Продление самого WebBrowser refresh token через `renewRefreshToken()` ограничено. При его истечении или отказе Steam нужна повторная ручная авторизация. [Документация steam-session](https://github.com/DoctorMcKay/node-steam-session#getwebcookies)

Перед подключением таймера вручную проверьте на MCG согласованный провайдер и выделенный аккаунт. Провайдер должен вернуть cookie `steamLoginSecure` для домена `steamcommunity.com`. Через `relay.session check --steam-id64 '<SteamID64 Relay>' --credential-file '<приватный файл кандидата>'` проверьте аккаунт и срок офлайн. Для проверки Steam установите cookie командой выше, перезапустите только менеджер и дождитесь `relationship_check: confirmed`. При включённых путях коллектора и планировщика проверьте восстановление `participants.json` и `queue.json`, время запуска Ingest и счётчики квот. Повторите проверку с отказом провайдера на синтетических данных. Действующая cookie должна сохраниться.

В текущем релизе действует ручной режим. Команды первичного входа, включения и отключения таймера появятся вместе с согласованным провайдером.

### Обновление менеджера и мониторинга Community

1. Сначала обновите Timeweb из проверенного коммита `main`. Подготовьте релиз с существующим Compose-проектом и томами по [инструкции Timeweb](../DEPLOYMENT_NOTES.md#contract-relay-scheduler-на-timeweb). Из подготовленного каталога запустите `bash scripts/deploy-current.sh` и проверьте `curl -fsS https://deadlock-contracts.online/api/ready`. Обновление пересобирает сайт и worker. Схема базы для Community telemetry прежняя.
2. На MCG подготовьте тот же SHA в отдельной копии и проверьте артефакт перед запуском. Выполните в одной оболочке, подставив проверенный SHA.

   ```bash
   release_sha='<проверенный полный SHA из main>'
   git -C "$HOME/dc-relay-src" fetch origin main
   git -C "$HOME/dc-relay-src" merge-base --is-ancestor "$release_sha" origin/main
   checkout=$(mktemp -d)
   git -C "$HOME/dc-relay-src" worktree add --detach "$checkout" "$release_sha"
   cd "$checkout"
   python3 -m unittest discover -s relay -p 'test_*.py'
   bash -n relay/deploy.sh
   sudo systemd-analyze verify --recursive-errors=no relay/systemd/contract-relay-manager.service
   previous_sha=$(basename "$(readlink -f /opt/contract-relay-manager/current)")
   sudo bash relay/deploy.sh stage "$release_sha"
   docker inspect --format '{{.Id}} {{.State.StartedAt}}' contract-relay-ingest
   ```

3. После успешных проверок активируйте менеджер и издатель. Сравните ID и время запуска Ingest до и после. Сверьте счётчики квот в сводке Scheduler и проверьте состояние восстановления после перезагрузки.

   ```bash
   sudo bash relay/deploy.sh activate "$release_sha"
   sudo systemd-analyze verify --recursive-errors=no /etc/systemd/system/contract-relay-manager.service
   sudo systemctl is-active contract-relay-manager.service contract-relay-publisher.timer
   sudo systemctl is-enabled contract-relay-recovery.service
   docker inspect --format '{{.Id}} {{.State.StartedAt}}' contract-relay-ingest
   sudo ls -l /run/contract-relay-collector/{participants,queue}.json
   ```

4. Проверьте раздел Steam Community в админке и локальный файл `/var/lib/contract-relay-manager/steam-session.json`. Для сквозной проверки используйте [Health API и порядок диагностики](../docs/development/contract-relay-monitoring.md#сессия-steam-community). Проверка доставки описана в [настройке уведомлений](../docs/contract-relay-notifications.md#проверка-уведомлений-community).

Значение `SetCredential=steam-login-secure:relay-community-unconfigured` служит несекретным fallback для systemd 255. Менеджер определяет его как `missing`, публикует heartbeat и оставляет допуск к сбору закрытым. Существующий drop-in с `LoadCredential=steam-login-secure:/etc/contract-relay-manager/steam-login-secure` имеет приоритет при наличии файла. При отсутствии файла применяется fallback. В режиме `--heartbeat-only` менеджер передаёт состояние узла без Community-сессии. Права каталога `0700` и файла `0600` сохраняются. [systemd 255](https://www.freedesktop.org/software/systemd/man/255/systemd.exec.html#Credentials)

Для возврата менеджера из того же каталога исходников запустите `sudo bash relay/deploy.sh rollback "$previous_sha"`. Для возврата сайта поднимите прошлые `web` и `worker` по [инструкции Timeweb](../DEPLOYMENT_NOTES.md#contract-relay-scheduler-на-timeweb). Если сначала откатывается Timeweb, новый менеджер повторит первый отклонённый heartbeat в прежнем формате и продолжит отправлять этот формат до подтверждения поддержки. Старый менеджер работает с новым Timeweb. Операции отката менеджера используют прежнюю cookie и не требуют пересоздания Ingest.
