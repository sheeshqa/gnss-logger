# Stage 4.7g — актуальная проверка именования после 4.7b–f

Дата: 2026-12-11. Основание: отдельное поручение начать 4.7g.
Baseline: commit `5c09554`, 670 tests / 669 PASS / 0 FAIL / 0 ERROR /
1 известный SKIP. Основная реализация уже существует; она не выполняется заново.

Статус: **работа начата; актуальная приёмка пока не завершена**.

## Контракт и проверяемые области

Основание — [предложение](stage4_7g_data_layout_proposal.md) и
[исторический отчёт реализации](stage4_7g_implementation_report.md).
Последний описывает состояние на 2026-12-03, а не новые результаты текущей работы.

- Внутренние run/attempt/artifact/operation UUID сохраняют идентичность;
  пользовательские имена не заменяют ownership/provenance.
- Пользовательский root отделён от внутренних manifest, индексов и отчётов.
  Primary — `BASE_primary_p001`, сегменты — `BASE_sNNN`/`BASE_undated_sNNN`;
  BASE содержит станцию, подтверждённую модель и единую UTC-опору сессии.
- Namespace: `STATION/MODEL/YYYY/MM/BASE`; `_rNNN` разрешает коллизии сессий.
  Индексы сегментов относятся к run; удаление файла не освобождает индекс.
- OBS/NAV наследуют проверенный stem источника, повторные конвертации получают
  отдельные `convert_UTC_oNNN` с durable claims и внутренним operation UUID.
- Внешние UBX без подтверждённых metadata не приобретают выдуманные station/model/
  observation UTC; их результаты отделяются от owned-сессий.
- Descriptor layout/session v1 не заменяет авторитетные recording manifest v1/v2.
  History/GUI открывают реальные UBX/RINEX, сохраняя различие primary/segment.
- Primary финализируется same-volume move без дополнительной payload-копии;
  аварийная сверка intent/descriptor/manifest не выдаётся за автоматический ремонт.
  Проекция, если включена, остаётся отдельным производным UBX-представлением.
- Для будущего Drive связь должна опираться на UUID/hash/revision, не на basename.
  Абсолютные locators пока не являются переносимым экспортным контрактом.

Пример нового архива (не миграция старых данных):

```text
user/GNSS/ZED-F9P/2026/12/GNSS_ZED-F9P_20261211_080000/
  session.json
  ubx/primary/GNSS_ZED-F9P_20261211_080000_primary_p001.ubx
  ubx/segments/GNSS_ZED-F9P_20261211_080000_s001.ubx
  rinex/convert_20261212_080500_o001/
    operation.json
    GNSS_ZED-F9P_20261211_080000_s001.obs
    GNSS_ZED-F9P_20261211_080000_s001.nav
internal/<run_id>/attempts/<attempt_id>/
  manifest.json
  layout.json
  report.json
```

RINEX в примере находится внутри сессии при совпадении output_root/user_root;
при отдельном output_root зеркалируется относительный namespace сессии.

## G-01: подтверждённая UTC около полуночи оставляла UNDATED

Синтетическое воспроизведение: первый RAWX `2026-10-26T23:59:59Z`, затем
навигационное сообщение после задержки доставки более 5 с, затем непрерывные
RAWX `2026-10-27T00:00:00Z` и `00:00:01Z`. Оба режима, primary-only и projection,
завершались с подтверждённым временем, но descriptor.reference_utc оставался null.
Новый тест до исправления: 1 test / 2 failing subtests, 2,679 с.

Причина: [SessionLayout.observe](../gnss_logger/recording/layout.py) и
[Projection._prepare_naming](../gnss_logger/recording/projection.py) использовали
`release_day` как признак подтверждения UTC. После 4.7b этот день специально
равен null для неоднозначного удержанного диапазона через полночь, даже когда
пара RAWX уже подтвердила опору.

Исправление: именование использует переход кандидата в VALID с release;
опорой остаётся UTC первого RAWX подтверждённой пары. Политика времени и
маршрутизация диапазонов не изменены. Held-фрагмент остаётся UNDATED.
Новый [тест](../tests/test_stage47g_recording.py) после исправления проходит
обе ветки; дополнительно проверяет UNDATED-производный артефакт при проекции.

## G-02: единичный отказ чтения manifest при live Auto

Расширенный прогон восьми модулей: **75 tests / 74 PASS / 1 FAIL / 0 ERROR**,
62,491 с. Единственный FAIL —
`LayoutIntegrationTests.test_record_auto_history_and_repeat_share_owned_namespace`:
Auto получил `[Errno 13] Permission denied` при чтении terminal `manifest.json`
во время живой регистрации. Остальные проверки layout/conversion/history/GUI,
новый midnight-тест и старые проверки time/reset/leap/week прошли.

Два отдельных последовательных повтора того же сквозного теста прошли:
**2/2 PASS**, 13,854 с. Это не отменяет первоначальный FAIL. Подозревается
кратковременное Windows sharing-окно публикации/чтения terminal metadata;
точная причина и WinError по одному traceback не установлены. Производственный
retry/обход authority по этой гипотезе не добавлялся. Нужен отдельный
детерминированный сценарий с барьером/fault injection, затем узкое исправление
при подтверждении причины. Ошибки доступа не должны превращаться в разрешение
обрабатывать непроверенный файл.

## Текущая проверка и ограничения

Полная регрессия: **671 tests / 670 PASS / 0 FAIL / 0 ERROR / 1 прежний SKIP**,
456,399 с unittest / 459,241 с runner, exit 0. Единственный SKIP — локальный
пользовательский лог, не распространяемый с репозиторием. Новых SKIP/XFAIL нет.
Открытый G-02 в полном прогоне не повторился; это не доказывает его устранения.

Проверены 93 защищённых файла до и после регрессии: все совпали с прежним
эталоном; snapshot production/test Python-файлов совпал до, после прогона и
при аудите. Итоговый audit runner завершился с кодом 0. Последующая проверка
процессов не обнаружила оставшихся Python test runners или native convbin.
Диагностика изменённых Python-файлов и audit tool — без ошибок;
`git diff --check` — exit 0 (только уведомления LF/CRLF).

Доказательства:

- [Результаты регрессии](../../../reports/stage47g-acceptance-20261211-01/regression-final.json)
  и [полный журнал](../../../reports/stage47g-acceptance-20261211-01/regression-final.txt).
- [Аудит](../../../reports/stage47g-acceptance-20261211-01/summary.json),
  [до](../../../reports/stage47g-acceptance-20261211-01/protected-before.json) и
  [после](../../../reports/stage47g-acceptance-20261211-01/protected-after.json).
- [Инструмент аудита](../tools/stage47g_audit.py) отдельно сохраняет
  `verification_passed=true` и `acceptance_complete=false`, `open_findings=['G-02']`.
  Успех проверки данных не подменяет закрытие замечаний.

Существующие архивы не перемещались/переименовывались, научные данные и профиль
RINEX не менялись, настройки приёмников не применялись. Hardware/native convbin,
Drive, новая сборка и коммит/push не выполнялись. Условия прежней реализации
сохраняются: неподтверждённое имя может остаться UNKNOWN/UNDATED; восстановление
primary после crash требует явной сверки metadata; автоматического удаления нет.

Открытый G-02 не позволяет объявить актуальную приёмку 4.7g завершённой только
на основании успешных повторов или общей регрессии.
