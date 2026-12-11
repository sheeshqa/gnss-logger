# Stage 4.7g — актуальная проверка именования после 4.7b–f

Дата: 2026-12-11. Основание: отдельное поручение начать 4.7g.
Baseline: commit `5c09554`, 670 tests / 669 PASS / 0 FAIL / 0 ERROR /
1 известный SKIP. Основная реализация уже существует; она не выполняется заново.

Статус: **приёмка завершена 2026-12-11; G-01 и G-02 закрыты**.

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

## G-02: временный отказ чтения manifest при live Auto — исправлен

Расширенный прогон восьми модулей: **75 tests / 74 PASS / 1 FAIL / 0 ERROR**,
62,491 с. Единственный FAIL —
`LayoutIntegrationTests.test_record_auto_history_and_repeat_share_owned_namespace`:
Auto получил `[Errno 13] Permission denied` при чтении terminal `manifest.json`
во время живой регистрации. Остальные проверки layout/conversion/history/GUI,
новый midnight-тест и старые проверки time/reset/leap/week прошли.

Два отдельных последовательных повтора исходного сквозного теста прошли
(2/2 PASS), но первоначальный FAIL оставался открытым до детерминированного
воспроизведения. Проверка call path показала два чтения authority manifest:
eligibility discovery и последующая owned naming-проверка при переходе live
`manifest.start.json` → terminal `manifest.json`. Второй путь повторно открывал
JSON напрямую и обходил ранее добавленную защиту layout descriptor.

Исправление: общий `recording.layout.read_json` выполняет ограниченный retry
для Windows sharing/access `winerror` 5/32/33: до 11 попыток с задержками
10–100 мс. Eligibility и owned naming используют его для manifest/artifact JSON.
После открытия всё ещё обязательны прежние JSON/schema/IDs/ownership/hash
проверки; retry не меняет источник authority и не превращает ошибку в допуск.
Другие OSError, JSON/schema ошибки и устойчивый lock остаются отказом.

Добавлен детерминированный сквозной тест: во время live record→Auto→History→repeat
одна попытка открыть owned `manifest.json` получает synthetic `PermissionError`
с `winerror=5`; bounded retry позволяет пройти обычную строгую валидацию и весь
сценарий. Дополнительный unit-тест доказывает: `winerror=32` проходит после
временного отказа; PermissionError без разрешённого кода не повторяется; постоянный
WinError 32 завершается отказом после ровно 11 попыток. Оба исходных сквозных
теста и fault-injection проходят. Настоящее Windows sharing окно первоначально
наблюдалось как `Errno 13`, но номер WinError тогда не был сохранён; теперь
обработка ограничена документированными Windows-кодами, а не всеми PermissionError.

## Текущая проверка и ограничения

Полная регрессия после исправлений G-01/G-02: **673 tests / 672 PASS / 0 FAIL /
0 ERROR / 1 прежний SKIP**, 463,583 с unittest / 465,667 с runner, exit 0.
Единственный SKIP — локальный пользовательский лог, не распространяемый с
репозиторием. Новых SKIP/XFAIL нет. G-02 отдельно воспроизведён fault injection
и его тест завершился PASS в этом полном прогоне.

Тесты G-01/G-02: 77 профильных tests PASS; проверены recording/layout/conversion/
history/GUI, integration и Stage47e eligibility. Результат полного прогона
включает deterministic G-02 test с PASS. Проверены 93 защищённых файла до и после
регрессии: все совпали с прежним эталоном; snapshot production/test Python-файлов совпал до, после прогона и
при аудите. Итоговый audit runner завершился с кодом 0. Последующая проверка
процессов не обнаружила оставшихся Python test runners или native convbin.
Диагностика изменённых Python-файлов и audit tool — без ошибок;
`git diff --check` — exit 0 (только уведомления LF/CRLF).

Доказательства:

- [Результаты регрессии](../../../reports/stage47g-acceptance-20261211-02/regression-final.json)
  и [полный журнал](../../../reports/stage47g-acceptance-20261211-02/regression-final.txt).
- [Итоговый аудит](../../../reports/stage47g-acceptance-20261211-02/summary-final.json),
  [до](../../../reports/stage47g-acceptance-20261211-02/protected-before.json) и
  [после](../../../reports/stage47g-acceptance-20261211-02/protected-after-final.json).
- [Инструмент аудита](../tools/stage47g_audit.py) требует PASS G-02 fault-injection
  test в полном журнале, успешной регрессии, совпадения snapshot и 93 protected
  hashes; итог: `verification_passed=true`, `acceptance_complete=true`, blockers пусты.

Существующие архивы не перемещались/переименовывались, научные данные и профиль
RINEX не менялись, настройки приёмников не применялись. Hardware/native convbin,
Drive, новая сборка и коммит/push не выполнялись. Условия прежней реализации
сохраняются: неподтверждённое имя может остаться UNKNOWN/UNDATED; восстановление
primary после crash требует явной сверки metadata; автоматического удаления нет.

**Решение:** G-01 (midnight UTC naming) и G-02 (transient Windows manifest read)
закрыты по воспроизводимым сценариям. Подэтап 4.7g принят: имена сессии используют
подтверждённую UTC-опору даже если неоднозначный held-фрагмент остаётся UNDATED;
временное sharing denial ограниченно повторяется до строгой повторной проверки
authority. Постоянные/неизвестные ошибки остаются fail-closed. Старые архивы не
мигрировались. Это не завершает S46-03 по production BeiDou, 4.7h/4.7i или всю
Stage 4.7. Hardware, profile/converter, Drive и build не затрагивались.
