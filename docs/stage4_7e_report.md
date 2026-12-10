# Stage 4.7e — безопасная параллельная конвертация архивов

Дата: 2026-12-10. Статус: **ЗАВЕРШЁН В СОГЛАСОВАННОМ ОБЪЁМЕ S46-05**.

Итог: закрытые архивы и закрытые live-сегменты конвертируются без переноса из
общего root; активные/неподтверждённые источники и mixed directory отклоняются
до запуска конвертера. Регрессия: **638 / 637 PASS / 0 FAIL / 0 ERROR /
1 прежний SKIP**. Все 93 защищённых файла неизменны. Коммит не выполнялся.

Основание: S46-05 [согласованного плана](stage4_7_plan.md).
Входной baseline — commit `88d484b`, 617 tests / 616 PASS / 0 FAIL /
0 ERROR / 1 известный SKIP. Диагностика BeiDou завершена отдельно:
[4.7d](stage4_7d_report.md); этот подэтап не меняет decoder, профиль или маски.

## 1. Причина ограничения и воспроизведение

В GUI раньше запрещалось любое пересечение выбранного источника с metadata-
или daily-каталогом активной записи, включая родитель выбранного root.
Состояние конкретного файла не учитывалось. Поэтому доказанно закрытый архив
нельзя было конвертировать рядом с новой записью без перемещения.

Обратная проблема: selection молча исключал `.ubx.part` из каталога, а sources,
переданные напрямую, обрабатывались по одному. Не было общего all-or-nothing
допуска выбранного смешанного набора перед первым вызовом конвертера.
Один неизменный размер или расширение `.ubx` не доказывают закрытие файла.

Первые новые runtime-проверки воспроизвели отсутствие общей политики:
незарегистрированный сосед и внешний hardlink проходили, изменение внешнего
источника между выбором и snapshot не отклонялось до native-вызовов.

## 2. Общая политика допуска

Добавлен [Eligibility](../gnss_logger/conversion/eligibility.py), вызываемый из
[общего сервиса](../gnss_logger/conversion/service.py) до probe и любого convert.
Поэтому правило применяется к GUI, CLI и переданным Auto sources, а не только
к кнопке в GUI. Уже существующие проверки Auto ledger/reset сохраняются.

Для точного файла проверяются:

- manifest/start schema, run/attempt UUID и соответствие metadata-каталогу;
- CLOSED_COMPLETE artifact, точные path/bytes/SHA256;
- journal/connection ownership при наличии terminal manifest;
- для live derived artifact — matched connection из завершённых event-записей;
- layout mappings и canonical naming через существующий owned_naming;
- отсутствие конфликтующих владельцев одного пути;
- отсутствие symlink/junction в лексическом пути и single-link regular file.

PRIMARY допускается по STOPPED/VERIFIED terminal manifest с CLOSED_COMPLETE
и точным fingerprint выбранного файла. Exit 3 из-за качества/разрывов не
означает, что файл всё ещё открыт: исходный exit code сохраняется в evidence,
а допустимость конвертации не выдаётся за научную приёмку всей регистрации.
Закрытый DAILY/UNDATED можно допустить до terminal manifest всей сессии.
Это не вывод о завершённости primary по имени файла или состоянию GUI.

Для legacy без layout authority берётся из manifest/artifact, а не sidecar
неизвестного происхождения. Для user layout продолжают работать отдельные
metadata/user roots и существующие схемы. Архивы не переименовывались.

### Неизвестные внешние UBX

Сохранён явный legacy-контракт: выбранный внешний файл вне известных защищённых
пространств допускается **только как EXPLICIT_EXTERNAL_SNAPSHOT_ONLY**.
Это не подтверждение закрытия произвольного внешнего writer.
Его fingerprint фиксируется до исполнения; внутри recording namespace без
проверенного CLOSED_COMPLETE metadata такой fallback запрещён.

Непроверенные IDs внешнего API-Source не дают closure/naming ownership.
Если соответствующий внутренний attempt существует, отсутствие согласованной
artifact authority является отказом, а не поводом выдать источник за внешний.
Presentation-владение для явно переданного Source без IDs автоматически не
приписывается: сохраняется совместимость 4.7g, независимо от admission evidence.

## 3. Смешанные каталоги и отчётность

Набор immediate `.ubx` и `.ubx.part` проверяется до первого probe/convert.
При небезопасных членах выдаются `unsafe_inputs` с путями и причинами;
они также представлены FAILED-строками без опубликованных outputs.
Безопасные соседи при начальном отказе не конвертируются частично.

После выбора сохраняется состав каталога. Перед каждым следующим source
перечитываются authority/fingerprint; добавление/удаление кандидатов приводит
к явному отказу оставшейся работы. Если это произошло после завершения первой
конвертации, её уже опубликованные файлы сохраняются и отражаются в отчёте.
Проверка не рекурсивна: область выбора каталога не расширена скрытым обходом.

`source_eligibility` различает CLOSED_COMPLETE и внешний snapshot-контракт.
Отдельный authority содержит run/attempt/artifact UUID, metadata/manifest locator,
bytes/SHA и состояние/целостность/exit code регистрации, даже когда presentation
явно переданного Source остаётся внешним. Это не меняет stable receipt identity.
Conversion JSON остаётся v2, metadata v1/v2 не мигрируются.

## 4. Защита snapshot и интеграция GUI

До чтения проверяется лексический путь. Admission фиксирует SHA/bytes и
transient `(st_dev, st_ino)` в необязательном Source.file_identity.
В Source-части JSON это локальное диагностическое значение, а не переносимый
UUID или authority. При новом выборе вычисляется заново; в receipt identity
как условие повторной конвертации не включается.
Snapshot сверяет открытый handle до/после чтения, size, mtime, link count,
ctime одного handle и соответствие текущему pathname, затем SHA с admission.
Существующие повторные fingerprints после convbin и exclusive publication
не удалены. Реальная подмена файла одинаковыми байтами тоже отклоняется по identity.

На текущем Windows/Python 3.15 runtime выявлено: Path.stat и os.fstat могут
показывать разные значения legacy ctime одного закрытого файла, при совпадении
dev/ino/size/mtime/nlink. Поэтому ctime сравнивается только между наблюдениями
одного handle; между handle и pathname используются остальные поля.

GUI больше не блокирует каталог целиком. Он передаёт неизменяемые tuples
`recording_roots` и `protected_roots` в ConversionRequest; они только добавляют
защиту, не предоставляют ownership. Дисковая проверка идёт в conversion worker,
не в UI thread. Mock backend отдельно ограничивает эти roots своим sandbox.

Чтобы CLI/другой процесс видел user_root ещё до layout.json, стартовые metadata
теперь сохраняют additive `extensions.gnss_logger.recording.storage_roots`.
Старые записи без поля читаются; для них используются прежние manifest/layout
данные. Ненастроенный чужой metadata-root невозможно обнаружить автоматически:
его требуется явно включить в контекст/настройки.

## 5. Проверки и ограничения

Промежуточный прогон до последних усилений: 76 PASS — новые admission,
Stage31 и Stage47g conversion. Итоговый прогон после финального freeze приведён ниже.

Первый полный прогон сохранён без перезаписи:
[636 tests / 3 FAIL / 1 ERROR / 1 SKIP](../../../reports/stage47e-regression-20261210-01/regression-final.json),
[трассировки](../../../reports/stage47e-regression-20261210-01/regression-final.txt).
Обнаружены и разобраны:

- Старая Auto-фикстура имела невалидные строковые IDs `run/attempt/artifact`;
  заменены валидными UUID, смысл проверки передачи programmatic settings сохранён.
- Исторический GUI probe не имел user_root и ожидал прежнюю root-блокировку;
  фикстура дополнена, ожидание изменено на передачу запроса в общий worker.
- Подмена connection ownership теперь отклоняется раньше, как FAILED, а не
  только лишает reset-OBS fallback. Обновлено строгое отрицательное ожидание:
  no probe, unsafe_inputs и отсутствие опубликованных outputs.
- Найдена реальная гонка: между чтением start manifest и повторным exists мог
  появиться terminal manifest, после чего start ошибочно считался terminal.
  Отдельный deterministic repro сначала FAIL, затем PASS: выбор authority и
  его классификация теперь основаны на одном зафиксированном is_terminal.

После исправлений 22 целевых теста PASS, включая все прежние проблемные случаи,
синхронно воспроизведённую гонку и отдельный quality-exit 3. Второй полный прогон
выполнен в новом каталоге, первый результат не удалён.

### Итоговая регрессия и приёмка

GUI venv Python 3.15.1, QT offscreen: **638 tests / 637 PASS / 0 FAIL /
0 ERROR / 1 прежний SKIP**; 472.930 s unittest, 475.536 s runner.
Единственный SKIP — test_supplied_log_regression: локальный пользовательский лог
не распространяется с репозиторием. Snapshot всех production/test Python-файлов
до/после прогона и при финальном аудите совпал. Static diagnostics — без ошибок;
git diff --check — без whitespace ошибок.

18 новых admission/race проверок и 3 новых GUI проверки PASS. В частности:

| Критерий S46-05 | Свидетельство | Итог |
|---|---|---|
| Старый закрытый архив внутри общего root | Настоящий GUI/recorder/job/engine, synthetic invoker; RAWX и bytes растут | PASS |
| Закрытый сегмент текущей сессии | Actual on_segment callback до manifest.json | PASS |
| Active PRIMARY / unknown / mixed .part | Асинхронный FAILED, точные пути, no invoke/no outputs | PASS |
| Alias и подмена | Hardlink, junction ancestry, одинаковые bytes с новой filesystem identity | PASS |
| Custom roots и pre-layout CLI | Дополнительные metadata roots + persisted storage_roots | PASS |
| Два конвертера / повтор | Разные операции и outputs, исходный fingerprint сохранён | PASS |
| Cancel во время продолжающейся записи | Отменяется manual, RAWX/bytes продолжают расти | PASS |
| Гонка start → terminal | Deterministic FAIL-before/PASS-after и прежняя custom-root интеграция | PASS |
| Closure не равно научному качеству | VERIFIED/CLOSED_COMPLETE с quality-exit 3; code сохранён в evidence | PASS |

Свидетельства:

- [Итог регрессии](../../../reports/stage47e-regression-20261210-02/regression-final.json).
- [Полный журнал](../../../reports/stage47e-regression-20261210-02/regression-final.txt).
- [Финальный аудит](../../../reports/stage47e-regression-20261210-02/summary.json):
  protected_count=93, protected_unchanged=true, regression_source_match_now=true,
  passed=true.
- [Аудитор](../tools/stage47e_evidence.py) использует exclusive output; старые
  результаты не перезаписывает. Inventory до/после включает научные входы,
  рабочий TOML и рабочий convbin из предыдущего этапа.

Новые сценарии: закрытый live segment, старый PRIMARY, повторные/параллельные
операции с разными каталогами результатов, unknown neighbor, active primary,
mixed `.part`/unknown, custom roots, pre-layout CLI protection, hardlink,
junction/alias ancestry, изменение и подмена до snapshot, изменение состава
каталога. GUI проверяет настоящий recorder/queue/engine с синтетическим invoker,
рост RAWX/bytes, независимость Cancel и асинхронный отказ без native-вызовов.

Прежний Stage31 тест намеренно обновлён: `.ubx.part` теперь даёт отказ, а не
молчаливое исключение. После удаления этого кандидата из synthetic selection
проверка двух нормальных `.ubx` и boundary сохранена.

Ограничения:

- Нет обещания блокировки произвольного некооперативного внешнего writer или
  защиты от администратора, одновременно подменяющего данные и все metadata.
- Windows junction/NTFS identity проверяются на текущем хосте. Pathlib/os.fstat
  не требуют Windows; Linux/ARM64 в этом подэтапе не сертифицированы.
- Собственные metadata считаются доверенной локальной authority, не цифровой подписью.
- Источники хешируются дополнительно; на больших архивах это дополнительный I/O,
  но он не выполняется в GUI thread и не открывает serial port.
- Здесь не выполняется повторная научная обработка TEC/ROTI, аппаратный fault-
  injection или измерение отмены native child — последнее относится к 4.7f.

Исходные UBX/OBS/NAV, профиль, рабочий convbin и конфигурация приёмников не
менялись. Нет сборки приложения, Drive, перемещения архивов или commit/push.

## 6. Использование и дальнейший этап

Во время записи можно выбрать конкретный файл ранее завершённого архива или
закрытый сегмент в общем root. Перенос/дублирование UBX не требуется.
Если выбрать каталог с active .part или неподтверждённым соседом, операция
отклоняется с перечислением файлов. Режим поиска latest/session manifest
остаётся terminal-only, как прежде; live-сегмент выбирается по файлу.

S46-05 закрыт в указанном объёме. Следующий согласованный подэтап — 4.7f,
отмена процесса и отказоустойчивость; автоматически не запускался. Новый native
convbin на научных данных в 4.7e не запускался: доказательства этого подэтапа —
реальный application/GUI pipeline с синтетическим invoker и filesystem races.
Измерение отмены живого native child и расширенный fault-injection остаются 4.7f.
