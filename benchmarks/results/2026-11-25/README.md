# FlowForge · 25 ноября 2026

Windows 11, Docker Desktop с Linux containers, Docker Engine 28.1.1. Docker выделено 16 логических CPU и 7,65 ГиБ RAM. В каждом профиле Locust подавал нагрузку 20 секунд. Перед следующим профилем обрабатывались все принятые запуски. Upstream-сервисы работали в режиме ok.

| Пользователи | Workers | HTTP RPS | Наблюдаемые запуски/с | Завершено в БД | p50 / p95 / p99 в БД, с | Ошибки HTTP | Retry |
| ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| 10 | 1 | 18,19 | 3,11 | 66 из 66 | 1,69 / 2,07 / 2,16 | 0 | 0 |
| 10 | 3 | 17,29 | 4,55 | 93 из 93 | 0,86 / 1,25 / 1,34 | 0 | 0 |
| 50 | 1 | 56,70 | 4,19 | 107 из 107 | 7,21 / 7,99 / 8,02 | 0 | 0 |
| 50 | 3 | 51,62 | 9,64 | 219 из 219 | 2,08 / 2,69 / 2,78 | 0 | 0 |
| 100 | 1 | 67,83 | 3,80 | 117 из 117 | 14,06 / 14,56 / 14,58 | 0 | 0 |
| 100 | 3 | 49,52 | 7,58 | 224 из 224 | 4,66 / 5,72 / 5,75 | 0 | 0 |

HTTP RPS суммирует POST login, POST webhook и GET execution. «Наблюдаемые запуски/с» считаются Locust по результатам, которые получил клиент. Время в БД измерено от создания execution до фиксации результата, включая очередь и ретраи. p50, p95 и p99 для отдельных HTTP-ручек сохранены в CSV.

| Пользователи | Workers | Пик готовых сообщений RabbitMQ | Пик CPU Workers, % | Пик RAM Workers, МиБ | Данные |
| ---: | ---: | ---: | ---: | ---: | --- |
| 10 | 1 | 0 | 52,8 | 69,0 | [HTTP и execution](workers-1-users-10_stats.csv) · [Ресурсы](workers-1-users-10.resources.jsonl) · [Итог](workers-1-users-10.json) |
| 10 | 3 | 0 | 61,9 | 194,8 | [HTTP и execution](workers-3-users-10_stats.csv) · [Ресурсы](workers-3-users-10.resources.jsonl) · [Итог](workers-3-users-10.json) |
| 50 | 1 | 68 | 101,0 | 70,7 | [HTTP и execution](workers-1-users-50_stats.csv) · [Ресурсы](workers-1-users-50.resources.jsonl) · [Итог](workers-1-users-50.json) |
| 50 | 3 | 0 | 283,8 | 195,3 | [HTTP и execution](workers-3-users-50_stats.csv) · [Ресурсы](workers-3-users-50.resources.jsonl) · [Итог](workers-3-users-50.json) |
| 100 | 1 | 120 | 101,4 | 71,3 | [HTTP и execution](workers-1-users-100_stats.csv) · [Ресурсы](workers-1-users-100.resources.jsonl) · [Итог](workers-1-users-100.json) |
| 100 | 3 | 0 | 278,0 | 195,6 | [HTTP и execution](workers-3-users-100_stats.csv) · [Ресурсы](workers-3-users-100.resources.jsonl) · [Итог](workers-3-users-100.json) |

Пики в таблице взяты из периодических снимков Docker и RabbitMQ. CPU складывается по Worker-контейнерам, 100% соответствует одному логическому ядру. Снимки также содержат данные API, PostgreSQL, RabbitMQ, relay и recovery. Короткие пики между снимками могут отсутствовать.

На профиле 100 пользователей три Workers снизили p95 серверного времени с 14,56 до 5,72 с. На каждый вариант приходится один короткий прогон. На задержки повлияли параллельные login, клиентский опрос, лимиты локального Docker и ожидание очереди.

[Конфигурация окружения](environment.json) · [Методика повторного прогона](../../README.md)
