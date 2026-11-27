<div align="center">
  <img src="frontend/public/logo.svg" alt="Логотип FlowForge" width="72">
  <h1>FlowForge</h1>
  <p><strong>Визуальный редактор сценариев с распределённым движком исполнения</strong></p>
  <p>Соберите граф из блоков, опубликуйте версию и проследите за выполнением каждой попытки.</p>
  <p>
    <img src="https://img.shields.io/badge/Python-3.12-3776AB?style=flat-square" alt="Python 3.12">
    <img src="https://img.shields.io/badge/React-19-146C81?style=flat-square" alt="React 19">
    <img src="https://img.shields.io/badge/PostgreSQL-17-4169E1?style=flat-square" alt="PostgreSQL 17">
    <img src="https://img.shields.io/badge/RabbitMQ-AMQP-BC4800?style=flat-square" alt="RabbitMQ">
    <img src="https://img.shields.io/badge/%D0%9B%D0%B8%D1%86%D0%B5%D0%BD%D0%B7%D0%B8%D1%8F-MIT-316B4C?style=flat-square" alt="Лицензия MIT">
  </p>
  <p>
    <a href="#быстрый-старт">Быстрый старт</a> ·
    <a href="#демонстрация">Демонстрация</a> ·
    <a href="#архитектура">Архитектура</a> ·
    <a href="#производительность">Производительность</a> ·
    <a href="#проверки">Проверки</a>
  </p>
</div>

<p align="center">
  <a href="docs/screenshots/workflow-editor.png">
    <img src="docs/screenshots/workflow-editor.png" alt="Редактор FlowForge с графом проверки состояния сервисов">
  </a>
</p>

Типичный сценарий FlowForge — проверить несколько сервисов параллельно, повторить запрос после временного сбоя и отправить одно уведомление по итогам проверок. Из истории запуска видно, какой запрос завершился ошибкой, когда началась повторная попытка и какая ветка графа сработала.

## Быстрый старт

Понадобится Docker с Compose v2. В Windows 11 используйте Docker Desktop в режиме Linux-контейнеров. Все команды выполняются из корня проекта.

**1. Создайте локальный `.env`.**

| Платформа | Команда |
| --- | --- |
| Windows PowerShell | `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/init_env.ps1` |
| Linux с OpenSSL | `sh scripts/init_env.sh` |

**2. Запустите сервисы и создайте демонстрационные данные.**

```sh
docker compose up -d --build --wait
docker compose run --rm api python -m app.demo --workflow
```

**3. Откройте интерфейс** и войдите с `DEMO_EMAIL` и `DEMO_PASSWORD` из `.env`. Сценарий **Service Health Monitor** появится в разделе «Сценарии» (Workflows).

[Открыть FlowForge](http://localhost:18080) · [Swagger UI](http://localhost:18080/docs) · [Проверка готовности](http://localhost:18080/health/ready)

<details>
<summary>Порт, внешние сервисы и остановка</summary>

Согласованно измените `FLOWFORGE_PORT` и `FLOWFORGE_ORIGIN`, если нужен другой порт. Для исходящих HTTPS-запросов перечислите точные имена разрешённых хостов через пробел в `FLOWFORGE_UPSTREAMS`. Команда инициализации без `--workflow` создаёт пользователя без демонстрационного сценария.

```sh
docker compose down
```

</details>

## Возможности

| Раздел | Что можно сделать |
| --- | --- |
| **Сценарии** (Workflows) | Создавать, дублировать и удалять сценарии, видеть опубликованную версию и последний статус |
| **Редактор** (Workflow Editor) | Соединять блоки, задавать параметры, проверять граф, сохранять черновик, публиковать и запускать |
| **Запуски** (Executions) | Фильтровать историю, просматривать граф, входы, результаты и попытки, следить за статусом через SSE и повторять запуск |
| **Учётные данные** (Credentials) | Добавлять, обновлять и удалять зашифрованные ключи API и токены Telegram-ботов |

<details>
<summary>Семь типов блоков</summary>

| Блок | Назначение |
| --- | --- |
| Ручной запуск (Manual Trigger) | Принимает JSON при запуске из интерфейса |
| Вебхук (Webhook Trigger) | Принимает POST с токеном и защищает от повторного запуска по `Idempotency-Key` |
| HTTP-запрос (HTTP Request) | Вызывает разрешённый сервис с ограничением времени ожидания и повторами для GET |
| Условие (Condition) | Выбирает выход `true` или `false` по значению JSON |
| Преобразование (Transform) | Извлекает данные через JMESPath и сопоставляет поля |
| Объединение (Merge) | Собирает результаты активных входов в порядке рёбер графа |
| Telegram | Отправляет сообщение через Bot API или его локальную имитацию |

</details>

## Демонстрация

**Service Health Monitor** параллельно проверяет три локальных сервиса. Если один из них остаётся недоступным после повторных попыток, сценарий формирует отчёт и отправляет уведомление через локальную имитацию Telegram.

```mermaid
flowchart LR
    H["Вебхук"] --> C["Каталог"] & P["Оформление заказа"] & I["Идентификация"]
    C & P & I --> M["Объединение"]
    M --> T["Сводка"] --> Q{"Есть сбой?"}
    Q -->|Да| A["Уведомление в Telegram"]
```

Откройте сценарий и нажмите **Run**. На странице запуска можно выбрать блок и посмотреть его вход, результат и историю попыток.

Для первого прогона полезен режим `transient` у каталога. Он покажет две попытки одного блока, первую с HTTP 503 и вторую с успешным ответом. Остальные проверки продолжают выполняться независимо. Настройка режима приведена ниже.

[Список сценариев](docs/screenshots/workflows.png) · [Подробности запуска](docs/screenshots/execution-details.png) · [Учётные данные](docs/screenshots/credentials.png) · [Демонстрационный запуск](docs/screenshots/service-health-monitor.png)

<details>
<summary>GIF-демонстрация интерфейса</summary>

![Редактор, результаты запуска и учётные данные в FlowForge](docs/screenshots/flowforge-demo.gif)

</details>

<details>
<summary>Запуск через вебхук и имитация сбоев</summary>

Подставьте URL из вывода команды инициализации и значение `DEMO_WEBHOOK_TOKEN` из `.env`. Для нового запуска укажите новый ключ идемпотентности.

В Linux:

```sh
curl -X POST '<URL вебхука>' \
  -H 'Content-Type: application/json' \
  -H 'X-Webhook-Token: <токен>' \
  -H 'Idempotency-Key: demo-01' \
  -d '{"source":"demo"}'
```

В Windows PowerShell:

```powershell
Invoke-RestMethod -Method Post -Uri '<URL вебхука>' -ContentType 'application/json' -Headers @{
    'X-Webhook-Token' = '<токен>'
    'Idempotency-Key' = 'demo-01'
} -Body '{"source":"demo"}'
```

Переключите состояние сервиса каталога и запустите сценарий снова. В режиме `transient` первая попытка получает HTTP 503, а следующая проходит успешно. В режиме `unavailable` все попытки получают HTTP 503, после чего срабатывает ветка Telegram. Режим `ok` возвращает обычный ответ.

```sh
docker compose exec api python -c "import httpx; print(httpx.put('http://demo-upstreams:8001/control/catalog/transient').json())"
docker compose exec api python -c "import httpx; print(httpx.put('http://demo-upstreams:8001/control/catalog/unavailable').json())"
docker compose exec api python -c "import httpx; print(httpx.put('http://demo-upstreams:8001/control/catalog/ok').json())"
```

Для ручной проверки восстановления на выделенной локальной установке включите режим `timeout`.

```sh
docker compose exec api python -c "import httpx; print(httpx.put('http://demo-upstreams:8001/control/catalog/timeout').json())"
```

Запустите граф и дождитесь статуса **Running** у HTTP-блока. Затем остановите и снова запустите исполнитель.

```sh
docker compose kill -s SIGKILL worker
docker compose up -d worker
```

Верните сервис каталога в режим `ok`. После истечения срока аренды в истории появится следующая попытка. Готовая автоматическая проверка описана в разделе [«Проверки»](#проверки).

</details>

## Архитектура

```mermaid
flowchart LR
    UI["Интерфейс"] --> API["API"]
    API --> DB[("PostgreSQL")]
    R["Публикатор задач"] --> DB
    R --> MQ["RabbitMQ"] --> W["Исполнители"]
    W --> DB
    W --> EXT["Внешние сервисы"]
    REC["Восстановление задач"] --> DB
```

- **Планирование графа.** Алгоритм Кана проверяет зависимости и определяет топологический порядок. Независимые блоки запускаются параллельно, а блок объединения учитывает состояние всех предшественников, включая пропущенные ветки.
- **Версии сценариев.** Каждый запуск использует неизменяемый снимок опубликованного графа. Номер редакции защищает черновик от конфликтующих изменений.
- **Доставка задач.** Transactional Outbox сохраняет задачу и изменение состояния в одной транзакции PostgreSQL. RabbitMQ доставляет сообщения по модели at-least-once, а номер попытки и срок аренды защищают состояние от устаревших результатов.
- **Восстановление и повторы.** После истечения аренды задача может быть поставлена в очередь снова. Повторы GET используют экспоненциальную задержку со случайным разбросом.
- **История в реальном времени.** API передаёт события через SSE. Заголовок `Last-Event-ID` позволяет продолжить чтение после обрыва соединения.

<details>
<summary>Жизненный цикл запуска</summary>

```mermaid
stateDiagram-v2
    state "Ожидает запуска" as pending
    state "Выполняется" as running
    state "Завершён успешно" as succeeded
    state "Завершён с ошибкой" as failed

    [*] --> pending
    pending --> running
    running --> succeeded
    running --> failed
```

</details>

| Слой | Технологии |
| --- | --- |
| Серверная часть | Python 3.12, FastAPI, SQLAlchemy Async, Pydantic, HTTPX, JMESPath |
| Интерфейс | React 19, TypeScript, React Flow, TanStack Query, Tailwind CSS, shadcn/ui |
| Хранилище и очередь | PostgreSQL 17, Alembic, RabbitMQ, aio-pika |
| Инфраструктура и проверки | Docker Compose, GitHub Actions, Pytest, Hypothesis, Testcontainers, Vitest, Playwright, Locust |

[Обзор системы](docs/architecture/overview.md) · [Движок графов](docs/architecture/workflow-engine.md) · [Жизненный цикл](docs/architecture/execution-lifecycle.md) · [Доставка сообщений](docs/architecture/message-delivery.md) · [База данных](docs/architecture/database.md) · [Восстановление](docs/architecture/failure-recovery.md) · [Масштабирование](docs/architecture/scaling.md) · [Архитектурные решения](docs/adr/) · [План разработки](ROADMAP.md)

## Производительность

Локальные прогоны Locust сравнили один и три процесса-исполнителя. Значения ниже показывают **p95 от создания запуска до записи результата** в PostgreSQL, включая ожидание в очереди.

| Виртуальные пользователи | 1 исполнитель | 3 исполнителя |
| ---: | ---: | ---: |
| 10 | 2,07 с | 1,25 с |
| 50 | 7,99 с | 2,69 с |
| 100 | 14,56 с | 5,72 с |
| 500 | 55,68 с | 18,49 с |

Все принятые запуски завершились успешно. Профили на 10–100 пользователей подавали нагрузку 20 секунд, отдельный стресс-прогон на 500 пользователей длился 40 секунд. В отчётах сохранены задержки HTTP, пропускная способность, размер очереди RabbitMQ, нагрузка на процессор и потребление памяти.

В стресс-прогоне при одном исполнителе в очереди RabbitMQ наблюдалось до 882 готовых сообщений. При трёх исполнителях в периодических снимках готовых сообщений не было. Эти замеры описывают демонстрационный граф и локальную конфигурацию Docker Desktop. Задержка публикатора задач отдельно не измерялась.

[Основные замеры](benchmarks/results/2026-11-25/README.md) · [Стресс-прогон](benchmarks/results/2026-11-25-stress/README.md) · [Как повторить замеры](benchmarks/README.md)

## Проверки

GitHub Actions включает проверки Python и TypeScript, сборку Compose, сверку миграций и сквозные сценарии.

<details>
<summary>Серверные проверки</summary>

Из каталога `backend`:

```sh
uv sync --locked
uv run ruff check .
uv run ruff format --check .
uv run mypy app migrations
uv run pytest -m 'not integration'
uv run pytest -m integration
```

Интеграционные тесты поднимают PostgreSQL и RabbitMQ через Testcontainers. Если Docker Desktop выдаёт ошибку запуска Ryuk, задайте `TESTCONTAINERS_RYUK_DISABLED=true` для текущего процесса. Тестовые контейнеры останавливаются контекстными менеджерами.

</details>

<details>
<summary>Проверки интерфейса и сквозные сценарии</summary>

Из каталога `frontend`:

```sh
npm ci
npm run lint
npm run typecheck
npm test
npm run build
npx playwright install chromium
```

Для сквозных проверок запустите Compose, создайте демонстрационный сценарий и передайте `DEMO_EMAIL`, `DEMO_PASSWORD` и `DEMO_WEBHOOK_TOKEN` из `.env` в окружение терминала. Выполните `npm run test:e2e`. Переменная `FLOWFORGE_CAPTURE=1` сохраняет снимки в `docs/screenshots`.

</details>

<details>
<summary>Проверка восстановления после отказов</summary>

На выделенной локальной установке команда из корня проекта проверяет параллельное выполнение, повторы после HTTP 503, уведомление через локальную имитацию Telegram, остановки исполнителя, RabbitMQ и PostgreSQL, а также возобновление потока SSE.

```sh
uv run --locked --project backend python scripts/check_recovery.py
```

</details>

## Безопасность и ограничения

Исходящие HTTP-запросы используют список разрешённых хостов и проверенный IP-адрес. Ключи и токены шифруются Fernet и подставляются по идентификатору учётных данных. История запусков содержит входные и выходные JSON-данные, поэтому секреты следует хранить в разделе Credentials.

FlowForge рассчитан на контролируемую локальную установку. Поддерживаются ацикличные графы из семи типов блоков. Изоляция организаций и выполнение произвольного кода выходят за рамки проекта. Модель at-least-once допускает повтор внешнего побочного эффекта. Для публичного развёртывания настройте TLS, ограничения входящего и исходящего трафика, список разрешённых хостов и отключите демонстрационный режим. [Модель безопасности](docs/architecture/security.md)

## Структура проекта

| Каталог | Содержимое |
| --- | --- |
| [`backend/`](backend/) | API, движок графов, блоки, фоновые процессы и миграции |
| [`frontend/`](frontend/) | Интерфейс, редактор и тесты Playwright |
| [`docs/`](docs/) | Архитектура, решения и снимки интерфейса |
| [`benchmarks/`](benchmarks/) | Сценарии и результаты Locust |
| [`scripts/`](scripts/) | Инициализация локального окружения и проверка отказов |

## Лицензия

[MIT](LICENSE). Перед публикацией укажите правообладателя в файле лицензии.
