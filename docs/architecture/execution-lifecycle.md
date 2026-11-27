# Жизненный цикл запуска

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> running
    running --> succeeded
    running --> failed
```

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> queued
    pending --> skipped
    queued --> running
    running --> succeeded
    running --> failed
    running --> retry_scheduled
    retry_scheduled --> queued
```

Результат принимается только для активной попытки с действующей lease. Терминальные состояния сохраняются при повторной доставке. Повтор запуска создаёт новую запись с исходной опубликованной версией и теми же входными данными.
