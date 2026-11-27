# Архитектура FlowForge

API, relay, worker и recovery запускаются независимо из одного Python-образа. PostgreSQL хранит черновики, неизменяемые публикации и журнал исполнения. RabbitMQ доставляет ссылки на попытки. Браузер обращается к API через same-origin reverse proxy.

```mermaid
flowchart LR
  Frontend --> API
  API --> PostgreSQL
  Relay[Outbox Relay] --> PostgreSQL
  Relay --> RabbitMQ
  RabbitMQ --> Workers
  Workers --> PostgreSQL
  Workers --> Upstreams[External Services]
  Recovery[Recovery Service] --> PostgreSQL
```

API версионируется под `/api/v1`. Сессия передаётся HttpOnly cookie, изменяющие запросы должны включать CSRF-токен. Webhook использует отдельный секрет и поддерживает deduplication по Idempotency-Key. Списки используют limit/offset. Поток событий адресуется по execution ID и возобновляется по Last-Event-ID.

Процессы синхронизируются короткими транзакциями. Блокировка строки execution сериализует решения планировщика конкретного запуска. Внешний I/O происходит после завершения транзакции, поэтому два независимых блока могут выполняться одновременно.
