# Stage 4.7h — исследование политик хранения

Дата: 2026-12-11. Основание: согласованный [план 4.7](stage4_7_plan.md) и
поручение выполнить 4.7h, приёмку и коммит. Это **исследовательский подэтап**:
оценить полный архив, экономичное хранение и primary-only, а не включить удаление.
Статус: **4.7h принят в исследовательском объёме**. Runtime-политики хранения
не внедрялись; приёмка исследования не является приёмкой будущего GC.

## 1. Итоговое архитектурное решение

Сохранить текущий default `keep_all`. Разделить три независимых выбора:

1. **Что записывать:** primary всегда; производная UBX-проекция по явному выбору.
2. **Что хранить локально:** исходники, результаты, metadata и возможный кэш
   восстановимых сегментов; это отдельная будущая политика жизненного цикла.
3. **Что передавать удалённо:** отдельный будущий upload/export plan, не удаление
   локальных данных вследствие успешной загрузки.

| Вариант | Состав | Возможность сейчас | Auto / цена ограничения |
| --- | --- | --- | --- |
| Полный архив | Primary + включённые derived UBX + все опубликованные результаты + metadata | Да: `retention_policy=keep_all`, проекция включена отдельно | Существующие live Auto, deferred/resume, reset-OBS и recovery сохраняются |
| Primary-only | Primary + metadata; RINEX только если его отдельно запросить | Да для **новой** записи без `daily_root`; `user_root` задаёт имена, не включает проекцию | Live Auto сейчас недоступен: ему нужен closed derived artifact; manual conversion terminal primary доступна |
| Экономичный архив | Primary + metadata + выбранные результаты; derived UBX как ограниченный восстановимый кэш | **Нет**, требуется отдельная реализация и согласование | Нужны dependency pins, доказанное восстановление сегмента и storage-state resolver; простое удаление ломает resume |

Термины primary-only и economical в этой таблице — пользовательские варианты,
а не новые допустимые значения `RecordSettings.retention_policy`. В текущем
контракте разрешён только `keep_all`; в CLI также только этот вариант.
Новых переключателей, значений схем или действующего GC в 4.7h не добавлено.
Старые архивы не мигрируют. Первичные журналы автоматически не удаляются.

## 2. Что подтверждено кодом

Использован [подход проверки Python по фактам](../tools/stage47h_storage_study.py):
сначала зависимости в коде и runtime проверки, затем выводы. Это локальное
исследование; внешние сервисы и интернет для установления контрактов не нужны.

| Компонент | Проверенный контракт | Вывод для хранения |
| --- | --- | --- |
| [RecordSettings](../gnss_logger/recording/contracts.py) | `retention_policy != keep_all` отклоняется | Нельзя объявить economical реализованным через новое имя в документации |
| [RecordController](../gnss_logger/recording/controller.py) | `_projection_root()` требует `daily_root`; при его наличии `user_root` меняет destination | Новый user root без daily root — один primary, а не две payload-копии |
| [run_recording / RecordingHandle](../gnss_logger/application/recording.py) | Auto configuration без daily root отклоняется до запуска | Primary-only и live Auto сейчас несовместимы по API |
| [Projection](../gnss_logger/recording/projection.py) | Производные FRAME ranges сопоставлены с primary offsets; OPAQUE/TAIL учитываются отдельно | Derived UBX не заменяет точный primary и не гарантирует сохранность каждого принятого байта |
| [Layout](../gnss_logger/recording/layout.py) | Primary переносится с intent/commit, номера и UUID закреплены | Перенос primary не является retention delete; повторно использовать номера нельзя |
| [Auto ledger](../gnss_logger/conversion/auto_ledger.py) | Хранит path/UUID/bytes/SHA и состояние принятой работы | Удаление файла не является выполнением или отменой задания |
| [validate_auto_artifact / resume_auto](../gnss_logger/application/auto_resume.py) | Только собственный CLOSED_COMPLETE DAILY/UNDATED; исходник проверяется заново | Удалённый segment сегодня не возобновляется автоматически из primary |
| [Auto execution recovery](../gnss_logger/conversion/auto_execution.py) | Ticket связан с исходником, profile, executable и operation; проверяет source и receipt | Нельзя удалить source, оставив ticket, и обещать прежний контракт восстановления |
| [Reset policy](../gnss_logger/conversion/reset_policy.py) | Доказательства RAWX эпох и ownership/ranges нужны для Auto OBS-only | Экономия не должна выкидывать provenance или превращать OBS-only в полный результат |
| [Conversion engine](../gnss_logger/conversion/engine.py) | Рабочий snapshot нужен для защиты от изменяемого input; recovery scan может быть read-only | Временный snapshot — ресурс операции, не новая постоянная архивная копия |
| [HistoryService](../gnss_logger/application/history.py) | Recorded integrity отделена от present и independent verification | Намеренно выселенный кэш нельзя показывать как неизвестно потерянный файл или как новый VERIFIED |
| [Recording CLI](../gnss_logger/recording/cli.py) | Общие status/verify/recover пока NOT_IMPLEMENTED | `recover_primary` и replay-tool не означают готового универсального recovery CLI |

## 3. Измерение реального объёма

Источник: две сохранённые длительные сессии — F9P 24 ч и X20P 20 ч. Длительность
X20P намеренная, не потеря четырёх часов. Имена/сегментация этих архивов исторические;
они не являются прогнозом числа сегментов после 4.7b и не переименовывались.

Метод: [инструмент исследования](../tools/stage47h_storage_study.py) читает
manifest/artifact JSON, проверяет ownership, CLOSED_COMPLETE и размеры файлов;
рассчитывает сумму уникальных путей опубликованных OBS/NAV из сохранённых
daily audits. Защищённые 93 файла независимо хешируются до и после проверки.
Metadata — все текущие не-UBX файлы внутри конкретного attempt, включая checkpoints,
receipts, ranges, manifests, отчёты и события. Они не считаются «бесплатными».

Обозначения: `P` — primary bytes; `S` — закрытые derived UBX bytes;
`M` — текущие внутренние metadata bytes; `R` — уникальные опубликованные OBS/NAV
в выбранных сохранённых отчётах. Это логический размер файлов, не allocated disk
blocks и не полный расход всего диска. Conversion-sidecar metadata и другие
операции вне выбранных audits в `R` не включены, поэтому `P+S+M+R` — определённая
выборка, а не исчерпывающий объём всех результатов приложения.

Модели, **не выполненные операции**:

- Полный измеренный набор: `P + S + M + R`.
- После будущего выселения всех eligible derived caches: `P + M + R`.
- Теоретическая экономия этой модели: `S / (P+S+M+R)`; пока часть сегментов
  pinned, фактическая возможная экономия меньше.
- Primary-only с нуля: `P + M₁` (и отдельно запрошенные `R₁`). Здесь `M₁/R₁`
  отличаются от исторического `M/R`; нельзя выдавать `P+M+R` за измеренную
  primary-only сессию. Этот вариант не пересоздавался на аппаратуре.

При нормальном чистом потоке `S≈P` даёт около 50% экономии **только UBX payload**,
но не всего архива. Для шума/повреждённых кадров/недописанного хвоста возможно
`S<P`: удаление primary потеряло бы непроецированные байты. Primary сохраняется.

### Измеренные результаты

Все значения в таблице — **байты**. Derived count включает DAILY и UNDATED,
а не только датированные сегменты: F9P 15 файлов, X20P 5 файлов. RINEX-пути
дедуплицированы внутри каждого набора: F9P 25, X20P 6.

| Набор | P | S | M | R (выборка) | P+S+M+R | Теоретическая доля S |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| F9P, 24 ч | 315 073 796 | 315 073 796 | 414 141 228 | 462 186 833 | 1 506 475 653 | 20,91% |
| X20P, 20 ч | 416 132 806 | 416 132 806 | 361 740 558 | 374 012 025 | 1 568 018 195 | 26,54% |

| Внутренняя metadata | F9P | X20P |
| --- | ---: | ---: |
| Количество всех metadata-файлов attempt | 75 883 | 65 592 |
| Количество checkpoints | 75 846 | 65 575 |
| Checkpoints, bytes | 272 361 292 | 235 605 865 |
| Receipts index, bytes | 73 583 243 | 67 061 547 |
| Frame ranges index, bytes | 31 182 093 | 26 996 699 |

**Вывод:** экономия derived cache потенциально существенна, но её нельзя описывать
как двукратное уменьшение всего архива. Отдельная крупная задача — рост metadata:
десятки тысяч checkpoint-файлов имеют заметную цену по байтам и числу операций
файловой системы. Большое число checkpoints само по себе не означает потери RAWX
или дефекта фазовых измерений. Это storage/performance-наблюдение на исторических
сессиях; оно не доказывает нынешнюю частоту checkpoint без нового измерения.

Для будущей оптимизации metadata сначала выяснить, какие checkpoints нужны
восстановлению и какие являются промежуточными diagnostic snapshots. Рассмотреть
новую ограниченную частоту/byte-stride для **новых** записей и versioned компактный
контейнер неизменяемых закрытых индексов. Не удалять старые checkpoints/receipts/
ranges и не изменять их hashes в существующих manifests. Сжатие требует отдельного
контракта logical hash vs stored-object hash и readers; степень сжатия здесь не
измерялась и обещаний по ней нет. Точный frame provenance должен сохраниться.

Для рабочего пространства требуются также: backlog растущей проекции, snapshot
крупнейшего конвертируемого источника для каждого parallel worker, результаты
до commit и резерв на fsync/metadata. Нет установленного универсального размера
резерва: оценка должна строиться по фактическим источникам/параллелизму, а при
невозможности записи — явная ошибка, не скрытое удаление старых primary.

## 4. Рекомендуемое будущее устройство economical

Рекомендуется bounded **derived cache**, а не режим «удалить primary после RINEX».
Реализация ниже — отдельная будущая работа, не код, выполненный в 4.7h.

### 4.1. Источник истины и пригодность восстановления

- Сохранять primary, terminal/start manifests, artifact UUID/fingerprint,
  точный range index, receipt index с временем доставки, события identity/time,
  layout/claims, Auto ledger/tickets, conversion receipts/validation и версии
  используемых алгоритмов/профиля/converter. Дедупликация одинаковых текстовых
  metadata в будущем возможна только через версионный контракт.
- `source_start/source_end` — **envelope**, не инструкция скопировать весь кусок.
  Для S использовать точные FRAME ranges именно его artifact UUID и destination
  offsets; проверить отсутствие пробелов/перекрытий в destination, связь с journal,
  итоговые bytes/SHA. OPAQUE/TAIL не дописывать к derived UBX ради совпадения границ.
- Для исторического replay исходной временной классификации важны receipts,
  time-policy version и checkpoints. Один RAWX UTC не восстанавливает историю
  задержек доставки. Для exact segment materialization предпочтительны сохранённые
  frame ranges, не повторная сегментация новым алгоритмом.
- У новой primary-only записи производных артефактов и исходных range/receipt
  индексов проекции может не быть. Будущая сегментация создаёт **новые** UUID и
  provenance, а не притворяется восстановлением ранее существовавших сегментов.

### 4.2. Физическое наличие отдельно от recording integrity

Не переписывать старые strict manifest v1/v2. Предлагается отдельный versioned
storage-state/retention ledger: artifact UUID, content hash, generation/revision,
canonical locator, состояние physical availability, причина, доказательства
восстановимости, operation/lease IDs. Он описывает наличие, но не выдаёт ownership.
Имена будущих полей/схем должны быть согласованы при реализации.

`PRESENT → EVICT_INTENT → EVICTED → MATERIALIZING → PRESENT` — пример будущего
жизненного цикла derived cache. `AMBIGUOUS/ERROR` требует явного разбора.
Pins — независимые leases зависимостей, не обнуление integrity и не state completed.
Primary не входит в разрешённое множество жертв GC; default остаётся keep_all.

### 4.3. Условия выселения derived cache

Выселение допустимо лишь после всех проверок:

1. Exact owned artifact закрыт и read-back verified, не `.part`/OPEN/UNVERIFIED;
   owning primary окончательно опубликован, доступен, fingerprint проверен.
2. Полные ranges и durable metadata обеспечивают exact reconstruction S.
3. Нет reader/converter/projection/verifier/export/upload lease; нет pending
   accepted/processing/deferred/disabled Auto-заданий, которым нужен этот source.
4. Для finished Auto подтверждён конкретный receipt и все реально published
   outputs/hashes; durable ledger outcome сохранён. Epoch accounting зафиксирован
   однократно. Статус OBS_ONLY остаётся incomplete, даже если его OBS валиден.
5. Есть durable intent с идентичностью и fingerprint; exclusive ownership и
   повторная проверка locks/alias/bytes непосредственно перед действием.

Off не означает «заданий нет»: принятые задания могут завершаться, deferred ждут
явного resume. Cancel завершает конкретную работу, но не разрешает сборщику
очистить очередь. Один SUCCESS в GUI и один имеющийся `.obs` недостаточны.
После ошибочного/частичного commit кэш остаётся pinned, а не удаляется для места.

Квоты задавать раздельно для derived cache и результатов конвертации. Автоматическое
удаление старых RINEX-операций также не входит в текущее поручение; repeated results
могут быть нужны для сравнения профилей/версий. Если все кандидаты pinned, сообщать
об исчерпании quota и выбранном действии, не переключаться на primary deletion.

### 4.4. Аварийность и возобновление

Будущий collector — отдельный один writer/lock с fsynced intent/commit. Crash
до intent оставляет данные; после intent до удаления и после удаления до commit
требует сверки path/fingerprint/state, без вывода по одному отсутствию файла.
Два неоднозначных payload не объединять, чужой existing target не перезаписывать.

Перед повторной конвертацией EVICTED artifact resolver материализует его из
primary в отдельный exclusive `.part`, сверяет bytes/SHA, атомарно публикует
по разрешённому canonical locator. UUID/stem/index/source fingerprint сохраняются,
но новый inode не выдаётся за старый snapshot file_identity. Затем заново выполнить
обычную eligibility/recovery проверку; не менять ticket/profile/converter для
подгонки к новым данным. Если destination занят чужим файлом или primary исчез,
остановиться с диагностикой. Материализация сама требует временного места.

Текущий `recover_primary` решает только проверенный same-volume перенос по intent;
он не восстанавливает всю сессию и не заменяет предложенный cache resolver.
Нынешний Auto recovery после receipt commit также требует существующего source,
поэтому внедрение collector раньше resolver небезопасно для текущего контракта.

## 5. History, GUI и будущий Drive

- Сохранять recorded VERIFIED как историческое решение; отдельно показывать
  `present`, `evicted_reconstructible`, `remote_only`, `missing_unexpected`,
  `materializing` и последнее независимое hash verification. Эти состояния —
  предложение будущего интерфейса, не уже доступные поля API.
- Открыть недоступный UBX — предложить явное materialize/download, а не искать
  соседний файл с похожим именем. Путь восстанавливается по UUID/ownership.
- В GUI будущий storage preset должен объяснять влияние на Auto до старта:
  primary-only сейчас исключает live Auto. Immutable recording settings не
  переключать во время записи; retention worker отдельно от stop/record worker.
- Drive mapping: storage/artifact UUID + revision/hash/bytes и remote file ID;
  папка/filename не идентичность. Загружать immutable committed artifacts, не
  growing `.part`. Remote upload success не равен read-back verification или
  резервной копии и не является разрешением локального удаления.
- Upload primary+segments дублирует логическое покрытие потока. Предложенный
  default экспорта: primary + provenance + выбранные RINEX, без derived caches,
  если получатель умеет точную материализацию; иначе explicit full bundle.
- Сейчас locators абсолютные. До Drive нужен отдельный portable bundle manifest
  с relative storage locators и validation; существующие manifests не переписывать.
- Локальный namespace lock не является распределённой блокировкой Drive.
  Linux/ARM64 не испытывались; pathlib и локальные immutable file contracts
  пригодны для продолжения, но atomic publication/fsync/locks требуют проверки
  отдельно на каждой файловой системе. Не считать сетевой/cloud root локальной NTFS.

## 6. План будущей реализации и испытаний

| Порядок | Изменение | Необходимая приёмка |
| --- | --- | --- |
| 1 | Версионные storage-state и independent policy/config snapshots | Legacy metadata неизменны; неизвестная policy отвергается; keep_all default |
| 2 | Read-only dependency/space planner (`dry-run`) | Точные P/S/M/R, unique paths, pins и причины отказа; никаких файловых изменений |
| 3 | Exact materializer/resolver до collector | FRAME ranges→S совпадают byte/SHA; multi-range, OPAQUE/TAIL, reset/day/week; occupied target/alias отказ |
| 4 | History/GUI availability и Auto lease integration | EVICTED отличается от corruption; deferred/disabled сохраняются; same operation recovery и счётчики однократны |
| 5 | Collector только derived caches | Нулевое число primary deletes; конкуренция, quota pinned, low disk, ENOSPC, permission, symlink/junction/hardlink |
| 6 | Crash/fault matrix | Crash до/после intent/removal/commit/materialization; stale leases после crash сверяются по owners; restart без потери jobs/results |
| 7 | Export/upload policy отдельно | Нет несанкционированных загрузок/удалений; exact IDs/hash, remote failure, remote-only restore, portable paths |

Приёмка реализации потребует отдельных новых тестов GC/materialization. Существующие
тесты хранения не доказывают работу ещё не написанного collector. Hardware power-cut,
build и подключение Drive остаются отдельными разрешениями.

## 7. Приёмка исследовательского подэтапа

| Критерий исследования | Итог |
| --- | --- |
| Три варианта и отличие доступного режима от предложения | PASS, разделы 1–2 |
| Численная оценка двух архивов и явная область измерения | PASS, раздел 3; sizes/ownership проверены; контрольные хеши ниже |
| Влияние на Auto/integrity/history/recovery/Drive | PASS, разделы 2, 4–5 |
| Рекомендация, риски, архитектура и план будущих испытаний | PASS, разделы 4–6 |
| Runtime-проверка primary-only и отказа несовместимого Auto | PASS; existing test и отдельный preflight ValueError |
| Сохранность входов и unchanged production/tests | PASS; 93/93 и snapshot совпали |
| Автоматическое удаление / runtime смена политики | Не выполнялись; `retention_applied=false`, `new_policies_implemented=false` |

Выполнены **8 существующих профильных tests / 8 PASS / 0 FAIL / 0 ERROR /
0 SKIP**, 8,372 с: primary-only, exact projection ranges, no-copy primary move,
аварийная финализация, legacy History, receipt reuse с однократным учётом,
отказ повреждённых outputs и возобновление после возврата исходного результата.
Дополнительно API preflight подтвердил отказ Auto без daily_root до запуска
контроллера/worker; аппаратный порт не открывался.

Полная регрессия не запускалась повторно без изменения production/tests:
переиспользован [полный прогон 4.7g](../../../reports/stage47g-acceptance-20261211-02/regression-final.json)
**673 tests / 672 PASS / 0 FAIL / 0 ERROR / 1 прежний SKIP**. Его полный snapshot
production/test Python-файлов **сравнён с текущим и совпал**, а не просто принят
по дате/commit. Новое в 4.7h — этот документ, запись в плане и исследовательский
инструмент; изменения G-02 в рабочем дереве пришли из уже проверенного 4.7g.

Во время исследования 93 защищённых UBX/OBS/NAV/JSON/profile/converter файла
хешировались до/после и совпали с эталоном. Размеры всех metadata checkpoints
проверялись stat; 93-file hash audit **не является отдельным хешированием всех
141 000+ metadata-файлов**. Тестовые fixtures изолированы во временных каталогах,
native convbin и COM не запускались. Не выполнялись изменения TEC/ROTI,
пересборка, загрузки Drive, миграция/переименование/удаление архивов.

Доказательства:

- [Исследование объёма с per-file sizes](../../../reports/stage47h-storage-20261211-01/storage-study.json).
- [Итог проверок](../../../reports/stage47h-storage-20261211-01/summary.json) и
  [журнал 8 тестов](../../../reports/stage47h-storage-20261211-01/focused-tests.txt).
- [Хеши до](../../../reports/stage47h-storage-20261211-01/protected-before.json),
  [после](../../../reports/stage47h-storage-20261211-01/protected-after.json) и
  [snapshot Python](../../../reports/stage47h-storage-20261211-01/source-snapshot.json).

**Решение приёмки:** исследовательский объём 4.7h выполнен; default `keep_all`
сохраняется. Для дальнейшего внедрения рекомендуется сначала resolver/материализация
и dependency planner, затем collector derived caches; metadata compaction —
отдельное измеряемое улучшение, не удаление доказательств. Внедрение новой policy
должно быть отдельной задачей по конкретному выбранному варианту.

4.7h не закрывает S46-03 BeiDou и не запускает 4.7i. Реализовывать перечисленные
будущие policies в текущем коммите не требуется: согласованный объём — исследование.
