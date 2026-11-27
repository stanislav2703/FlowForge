# Доставка сообщений

```mermaid
sequenceDiagram
  participant API
  participant PG as PostgreSQL
  participant Relay as Outbox Relay
  participant MQ as RabbitMQ
  participant Worker
  API->>PG: COMMIT run + node + event + outbox
  Relay->>PG: SELECT FOR UPDATE SKIP LOCKED
  Relay->>MQ: Постоянное сообщение
  MQ-->>Relay: Publisher confirm
  Relay->>PG: COMMIT published_at
  MQ->>Worker: Доставка {node_id, attempt}
  Worker->>PG: COMMIT claim и lease
  Worker->>PG: COMMIT результата и следующих задач
  Worker->>MQ: ACK
```

Relay обрабатывает одну запись за транзакцию с ограниченным временем ожидания confirm. Сбой после confirm оставляет outbox готовым к повторной публикации. Дубликат отвергается при claim, если номер больше не соответствует следующей ожидаемой попытке или узел вышел из queued. Невалидные сообщения отклоняются в dead letter queue. Задачи хранятся в durable queue и публикуются persistent. Гарантия относится к доставке при сохранности PostgreSQL и RabbitMQ volumes.
