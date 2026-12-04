# Stage 4.6c–d — приёмка приложения и реального оборудования

## Актуальный итог на 2026-12-03

**Общий статус — PARTIAL.** Установленная и portable-поставка прошли проверки
на доступном Windows-хосте. Реальная регистрация подтверждена для ZED-F9P и
ZED-X20P, включая длительные запуски без потери принятых байтов и RAWX-эпох.
Полная Auto-публикация всех наблюдений/сигналов пока не подтверждена: обнаружены
повторяемый reset-сегмент без опубликованного OBS и отсутствие BeiDou X20P в OBS.
Приёмка чистой Windows без Python и испытания отказов остаются NOT TESTED.

**X20P намеренно записывал 72000 с (20 ч), F9P — 86400 с (24 ч).** Пользователь
отдельно подтвердил выбор 20 часов: это штатная длительность испытания, не
досрочное завершение и не потеря четырёх часов данных. Тест X20P нельзя называть
24-часовым, но регистрация по заданной 20-часовой программе — PASS.

План сценариев: [Stage 4.6c–d](stage4_6_cd_test_plan.md).
Дополнительные задания пользователя впоследствии разрешили реальные GUI-тесты,
постоянную конфигурацию X20P, длительные записи и отдельную научную обработку;
первоначальные запреты плана не описывают весь последующий объём разрешений.
Новых аппаратных действий при обновлении этого документа не выполнялось.

### Основания и границы доказательств

- Сохранённые report/manifest, JSON конвертации, проверки хешей и сопоставления
  времён OBS/RAWX — инструментальные доказательства в пределах описанного объёма.
- Ручные действия GUI подтверждены сообщениями/скриншотами пользователя и, где
  доступны, итоговыми JSON. Это не автоматически воспроизводимые GUI-тесты.
- Cancel и параллельную запись/конвертацию пользователь отдельно разрешил
  считать PASS при анализе длительных данных. Это допущение сохраняется явно:
  новая инструментированная проверка времени команды и живого PID convbin
  в рамках этой сводки не проводилась.
- Mock, научные графики и тесты вспомогательных скриптов не заменяют аппаратную
  приёмку и не являются новым полным регрессионным прогоном приложения.

## 1. Сводка выполненной приёмки

| Область | Актуальный результат | Основание / ограничение |
| --- | --- | --- |
| Stage 4.6c: SHA256, portable/installed GUI и CLI, чужой cwd, Windows-only PATH | PASS на проверенном хосте | Исходные матрицы и хеши сохранены в историческом разделе ниже |
| Чистая Windows 10/11 без установленного Python | NOT TESTED | На хосте есть Python; исключение Python из PATH не эквивалентно чистой ОС |
| X20P: MON-VER, диагностика, 300 с, ручной Stop, реальные OBS/NAV | PASS с предупреждениями | [Аппаратная сводка X20P](x20p_acceptance_20261127.md) |
| F9P: MON-VER, 300 с, ручной Stop, Auto и реальные OBS/NAV | PASS с предупреждениями | [Недельная сводка и первичные ссылки](weekly_report_20261124_20261130.md) |
| GUI: история, открытие отчётов/каталогов, TOML Save/Load и перезапуск | Подтверждено пользователем | Не новый автоматизированный прогон всех настроек |
| Cancel закрытия при активной записи и подтверждённое закрытие | Подтверждено пользователем; X20P дополнительно проверен итоговым JSON | Запись продолжалась после Cancel; подтверждённый выход выполнялся без ручного Stop/диспетчера |
| Ручной Cancel, Auto Off/Cancel, параллельная запись и архивная конвертация | PASS принят по подтверждению/допущению пользователя | Для части сценариев есть JSON; единая новая PID-временная трасса живого convbin не получена |
| Последовательная работа X20P → F9P → X20P | Наблюдалась в ходе отдельных запусков | Не тест одновременной работы двух COM-портов и не исчерпывающая матрица hot-plug |
| X20P: сохранение конфигурации после полного обесточивания | Подтверждено пользователем и последующими записями RAWX/SFRBX без NMEA | Повторный VALGET Flash после power-cycle отдельно не выполнялся |
| F9P: 24-часовая регистрация | PASS | 86400 RAWX, полный учёт байтов, VERIFIED |
| X20P: заданная 20-часовая регистрация | PASS | 72000 RAWX, полный учёт байтов, VERIFIED |
| Auto по всем сегментам длительных записей | PARTIAL | У каждого запуска одна reset-эпоха первоначально без опубликованного OBS |
| Поддержка всех наблюдавшихся сигналов X20P в RINEX | PARTIAL | BeiDou есть в RAWX/NAV, но нет в OBS; сохраняются предупреждения о сигналах |
| Отказы питания/диска/доступа, аварийное завершение и восстановление | NOT TESTED в новой аппаратной матрице | Не начинались автоматически |

Версии приёмников по MON-VER: F9P HPG 1.13 / PROTVER 27.12, X20P HPG 2.11 /
PROTVER 50.11. Проверенные порты соответствующих запусков: COM3 и COM7.
Они не являются постоянным идентификатором устройства. Статус адаптера
hardware/FW unvalidated не заменялся утверждением о полной сертификации модели.

## 2. Длительные записи и целостность

| Показатель | F9P | X20P |
| --- | --- | --- |
| Run ID | `0698acfe4e4a4c658be4def73e6b8278` | `ea113a9f6280487887753ad63f292432` |
| Запуск UTC | 2026-11-30 06:19:20.363226 | 2026-12-01 08:01:45.935712 |
| Завершение финализации UTC | 2026-12-01 06:19:26.360614 | 2026-12-02 04:02:06.064019 |
| Задано | 86400 с / 24 ч | 72000 с / 20 ч |
| Ожидаемая частота | 1 Гц | 1 Гц |
| RAWX / SFRBX | 86400 / 2241472 | 72000 / 2597060 |
| received = written = synced = framed | 315073796 байт | 416132806 байт |
| pending / unarchived / opaque / unclassified | 0 / 0 / 0 / 0 | 0 / 0 / 0 / 0 |
| Пропуски RAWX, NMEA, checksum/decode errors, ошибки записи | 0 | 0 |
| Итог регистрации | STOPPED_COMPLETE, duration, exit 0, VERIFIED | STOPPED_COMPLETE, duration, exit 0, VERIFIED |
| Исходная публикация OBS | 86399 эпох | 71999 эпох |
| Дополнительное восстановление | Одна OBS-only эпоха; итог 86400 | Не выполнялось; итог 71999 |
| Датированные сегменты | 12 | 3 |

Дополнительные секунды до окончания финализации не являются продлением или
потерей заданной записи. Сброс часов обнаружен в обеих записях. Хеши primary
проверены до последующего перемещения части UBX пользователем:

- F9P: `42754b63e6d2b2510c95095f32959930ab7003eb885eeb489f060bfad8207e19`.
- X20P: `86da806797682d18f06ba283f9bf8e0626965587de150f5e640b8183875954b6`.

Сохранённые проверки:
[F9P](../../../reports/f9p_daily_20261201/verification.json),
[X20P](../../../reports/x20p_daily_20261202/audit.json),
[отчёт F9P](../../../reports/f9p_daily_20261201/report.md),
[отчёт X20P и сравнение](../../../reports/x20p_daily_20261202/report.md).
В настоящем обновлении исходники повторно не хешировались, копии Google Drive
не открывались и их сохранность отдельно не подтверждалась.

## 3. Выявленные проблемы и ограничения

Пункты ниже открыты; обновление документа не является их исправлением.

### S46-01 — избыточная сегментация при задержке доставки

При корректном expected_hz=1 у F9P появилось 12 датированных сегментов. Помимо
UTC-полуночи и одного reset, сохранённый offline replay выявил семь переходов
`gnss_discontinuity` при соседних RAWX с шагом ровно 1 с и два
`arrival_gap_or_clock_jump`. Они согласуются с порогами политики привязки времени
при задержках поступления данных, а не с девятью потерями GNSS-эпох.
Вместе с reset зафиксировано десять сбросов привязки.

Последствия: дополнительные файлы и Auto-операции, усложнение последующей
обработки; потери primary/RAWX не обнаружены. Конкретный источник задержек
(планировщик, USB, драйвер, диск и т. п.) не установлен. У X20P три датированных
сегмента согласуются с reset и полуночью; аналогичное дополнительное дробление
по итоговой структуре не выявлено. Следующее действие — воспроизводимая offline-
регрессия доставки непрерывного RAWX и отдельно согласованное уточнение политики.

### S46-02 — reset-сегмент с RAWX, но без NAV не публикуется в строгом режиме

Один undated-сегмент каждой длительной записи содержит одну reset-эпоху RAWX,
но недостаточную навигацию. Операция получает INCOMPLETE_NAVIGATION, OBS в
строгом режиме не публикуется: 86399/86400 и 71999/72000 исходных OBS-эпох.
Это объяснимое ограничение текущего контракта, но не полный PASS Auto-цепочки
и не утрата записанного UBX. Последняя SUCCESS_WITH_WARNINGS не описывает все
предшествующие операции.

Для F9P ранее применён существующий opt-in `--allow-obs-without-nav`: одна
проверенная эпоха опубликована отдельно, OBS_ONLY_INCOMPLETE_NAVIGATION, exit 3.
NAV этим не восстановлен. Для X20P такое восстановление не выполнялось.
Нельзя молча включать OBS-only или объявлять этот сегмент control-only SKIPPED.
Следующее действие — согласовать требуемое поведение и добавить регрессии reset/
закрытия/сводного результата, не ослабляя учёт целостности.

### S46-03 — BeiDou X20P отсутствует в OBS при наличии в RAWX и NAV

В RAWX X20P зафиксированы 34 уникальных SV-идентификатора BeiDou. В трёх NAV
есть 111, 158 и 79 записей BeiDou, но в опубликованных OBS нет наблюдений C.
Расхождение локализовано на переходе UBX → RINEX OBS, не на регистрации и не
только на выборе систем TEC. Разделить влияние масок, поддержки сигналов и
конкретного convbin без отдельного исследования пока нельзя.

Сохраняются предупреждения `Requested source signals missing in OBS: C6I,
E6B/E6X` и `Source RAWX signals outside the supported RINEX 3.02 profile:
3:7, 3:5`. Exit 0/SUCCESS_WITH_WARNINGS не доказывает поддержку всех сигналов.
Следующее действие — отдельная offline-проверка профиля/поддержки сигналов на
копиях входов. В этой работе профиль, конвертер и приёмники не менялись.

### S46-04 — ошибочный expected_hz влияет на сегментацию и Auto-очередь

В коротком F9P-тесте при фактических 1 Гц пользователь указал 0.001 Гц: за
72 RAWX получились 72 сегмента и поток INCOMPLETE_NAVIGATION. Сохранность
primary подтверждена. Эта проблема отличается от S46-01, наблюдавшейся при
правильных 1 Гц. Нужна отдельная защита от несоответствия ожидаемой частоты
и неконтролируемого образования заданий. Auto Off по контракту не отменяет
уже принятую очередь; его нельзя без согласования превращать в Cancel.
Подробности: [недельная сводка](weekly_report_20261124_20261130.md).

### S46-05 — слишком широкий запрет параллельной конвертации по каталогам

GUI блокирует источники внутри каталогов активной записи/суточной проекции,
включая старые закрытые файлы. Параллельная работа прошла после выбора
архивного источника вне этих каталогов. Это ограничение защиты путей, а не
отсутствие параллельной работы вообще. Нужно отличать закрытый архив от
растущего файла, сохраняя запрет чтения изменяемого источника.

### S46-06 — ограничения доказательств отмены и жизненного цикла

Cancel/Auto Off и параллельность приняты PASS по подтверждению/допущению
пользователя. Но не каждый INTERRUPTED/CANCELLED JSON доказывает завершение
именно живого convbin: некоторые операции завершались естественно или
отменялись до запуска. Это пробел инструментальных доказательств, не новый
подтверждённый дефект отмены. При необходимости закрыть его — отдельный тест
на сохранённых данных с PID, UTC команды и завершения, без угадывания момента.
Чистая ОС, отказы и восстановление также не объявляются проверенными по mock.

### S46-07 — ограничения фазовых данных и научной интерпретации

Для ГЛОНАСС X20P получено 19 спутников с конечной двухчастотной фазой против
23 у F9P. Ряды X20P сильно фрагментированы: 30211 дуг против 5060, а сохранённых
окон ROTI с шагом 30 с — 1372 против 18797. Причина `gap` внутри рядов выбранной
пары конкретного спутника не означает пропуск RAWX всей записи. Причина меньшей
доступности фазовой пары пока не диагностирована; считать это доказанным
дефектом регистратора или худшим аппаратным шумом нельзя.

BeiDou F9P присутствует в RAWX/OBS, но выбранная конечная пара B1I/B2I получена
только у C09/C10; у других проверенных строк встречаются пустые поля B2I.
Результат этих двух спутников не представляет всё созвездие. Фазовые индикаторы
не объявлялись доказанными cycle slips. Наблюдения четырёх G/E/R/C не являются
подтверждением приёма вообще всех существующих GNSS.

## 4. Дополнительная обработка данных — отдельно от аппаратного PASS

TEC/ROTI и описательные оценки быстрых флуктуаций рассчитаны для G/E обоих
приёмников, дополнительно R обоих и C F9P. Для R подключены реальные каналы из
OBS/NAV, неизвестные не заменялись нулём. Сравнение числа спутников разделяет
RAWX, OBS и конечные двухчастотные пары TEC.

Результаты и графики:
[расширенный отчёт по четырём системам](../../../reports/multignss_daily_20261202/report.md),
[Methods с формулами](../../../reports/x20p_daily_20261202/methods.md).
Это разные дни и интервалы 24/20 ч; для Galileo разные пары частот. Нет
независимой научной калибровки, DCB, маски высоты и VTEC. Отчёт не ранжирует
аппаратную точность приёмников и не заменяет эксплуатационную приёмку.

## 5. Остаток и критерии следующего этапа

1. Сохранить текущие результаты как доказательства успешной длительной
   регистрации; не требовать повторных 24 ч X20P только из-за намеренных 20 ч.
2. Подготовить offline-регрессии S46-01/S46-02 и отдельное исследование S46-03;
   реализацию исправлений согласовать, не менять аппаратуру автоматически.
3. Уточнить защиту expected_hz и закрытых архивных источников (S46-04/S46-05).
4. Если требуется инструментальный PASS отмены живого процесса — воспроизводимый
   отдельный тест с PID/временами. Ранее принятые пользовательские проверки не
   выдавать за новую PID-трассу.
5. Испытания отключений, нехватки места, прав доступа, crash/recovery начинать
   с изолированных синтетических сценариев. Реальные воздействия — только по
   отдельному разрешению; в этом обновлении не запускались.
6. После согласованных исправлений: полная регрессия, новая сборка/SHA256,
   installed/portable-приёмка и чистая Windows без Python, если доступна.

Обновление 2026-12-03 — только документация. Полный набор приложения не
запускался; baseline **443 / 442 PASS / 0 FAIL / 0 ERROR / 1 SKIP** — ранее
зафиксированный результат, не новый прогон. Новые проверки научных скриптов
не прибавлялись к этому baseline. COM, u-center, VALSET, новые сборки,
установка зависимостей, commit/push не выполнялись.

---

## Исторический протокол 2026-11-26 (сохранён без удаления доказательств)

Статусы NOT TESTED/PARTIAL ниже относятся к моменту первоначального протокола.
Актуальные результаты последующих GUI, F9P, power-cycle и длительных испытаний
приведены выше и имеют приоритет. Исторический текст не является текущим
перечнем невыполненных сценариев.

Первоначальный итог: Stage 4.6c PASS на проверенном хосте, чистая Windows
NOT TESTED; Stage 4.6d PARTIAL после первого X20P CLI-теста 300 с и конвертаций.
Mock results below do not establish receiver, real convbin, or scientific acceptance.

## Actual Stage 4.6c results

Fresh evidence directory: [stage46c-f997eb6f703f4810846c6fcb84c672aa](../../../reports/stage46c-f997eb6f703f4810846c6fcb84c672aa/).
Previous evidence and final delivery files were preserved. Repository additions
are this report and the test plan; no application/core/source, dependencies, main
venv, commit, or push changes were made. The existing GUI Python was configured as
`C:/Users/user/AppData/Local/GNSS/.venv-gui/Scripts/python.exe` (3.15.1).

| Check | Actual result |
| --- | --- |
| Final ZIP and original setup SHA256 | PASS, both match final SHA256SUMS (values below) |
| Final onedir build manifest | PASS, all 214 entries match size and SHA256; convbin absent |
| Fresh ZIP extraction in path with spaces | PASS, entire extracted payload inventory equals final onedir |
| Portable CLI `--help` | PASS, exit 0 |
| Portable native GUI acceptance | PASS, 6/6 processes, 69.904 s |
| Unique-identity installer compile/install | PASS, compile 85.968 s, setup exit 0, registered version 0.5.0.45 |
| Installed payload comparison | PASS, every final payload file matches SHA256 |
| Installed CLI `--help` | PASS, exit 0 |
| Installed native GUI acceptance | PASS, 6/6 processes, 64.500 s |
| Production Start Menu shortcut inventory | Unchanged, empty before and after |
| Clean Windows 10/11 VM without Python | NOT TESTED |
| Stage 4.6d initial X20P timed recording | PASS, real installed CLI, 300 s; details below |
| Remaining Stage 4.6d scenarios | NOT TESTED or partially covered as detailed below |

Both GUI matrices used the existing [native runner](../tests/stage45cd_native_smoke.py)
with `--exe <tested GUI EXE> --frozen-only --output <fresh directory>`. Portable ran
first, then compilation/install, then installed CLI/GUI. No concurrent GUI test
was launched by this task; parent confirmed its GUI test slot was idle.

Each matrix performed write and independent restart/read at requested and actual
DPR **1.0, 1.25, 1.5**. Each process exited 0, reported PASS, zero serial opens,
zero subprocess calls, all four coordinators shut down, and four screenshots
(48 screenshots across both matrices). Read phases verified persisted restart
state. Coverage includes four-page navigation/keyboard checks, synthetic history
details, preferences, TOML Save As/reload, mock cancellation and cooperative close.
The acceptance driver blocks `serial.Serial` and external `subprocess.Popen`.

CLI and frozen GUI children ran from foreign working directories, with PATH only
`C:/Windows/System32;C:/Windows`, and PYTHONHOME/PYTHONPATH removed from their
environment. Qt plugin path overrides were removed too. The host has Python;
this evidence does not replace clean-machine acceptance. GUI settings and generated
data used unique temporary `GNSS-GUI-MOCK/acceptance-*` roots, with isolated
LOCALAPPDATA for the test process tree. Production settings were not selected.

## Installer identity and retained installation

The original final setup was **hash-verified, not installed using its production
AppId**. An isolated setup was compiled using the existing
[installer template](../packaging/installer.iss), the verified Inno compiler, and
the same compile mechanism inspected in [validate_install.py](../packaging/validate_install.py).
Its AppId and AppGroup are both:

`GNSSLogger-Test-Stage46c-f8634643c0a245a9ab873332bc7a508d`.

Both HKCU/HKLM registry views and the test shortcut group were checked for identity
collisions before installation. Version 0.5.0.45 and the two expected test-group
shortcuts were verified. AppId/AppGroup differ from production, so the test setup
is **not byte-identical to the original setup**; the application payload is identical,
verified against every file of the final onedir after installation.

The actual installation is retained at
[installed app](../../../reports/stage46c-f997eb6f703f4810846c6fcb84c672aa/installed%20app/)
for the next stage. **No uninstaller, upgrade, or lifecycle validator was run.**
Installed GUI acceptance completed before any possible future lifecycle action.
No GNSS application process remained at the final read-only check.

## Hashes and primary evidence

| Artifact | SHA256 |
| --- | --- |
| Original final portable ZIP | `0115b3cec7fcba7c57a0594ffdaa96e761693752013135734a6fceb75309fa55` |
| Original final setup | `c9839e779cf84b87ebefcd252413805347db87417ce0c20664fe33ea993d2bfe` |
| Isolated test setup | `8b31f92ad2b50d7cc05dcdfa1d0652b1a1815ce6f1f524225041860d37b27484` |
| Final build manifest | `caf2f69804574e6b50c96f95fd16b46acb692019ac21b8fb9ea11103d4c74695` |
| status.json | `862ab7e297a889d0b3a43ed817809e56643e6e066f9b3c8a767e0c0cdc5f0c2b` |
| Portable aggregate.json | `f4d413c0560ae4a6022e6be7f9951dfbbadbd822794ae762726961ea6748725d` |
| Installed aggregate.json | `6497adeaf91dd735949ebf235636aae9f87bc4fd20b2ac4f0f49953044e4d9ce` |

- [Exact status and installation identity](../../../reports/stage46c-f997eb6f703f4810846c6fcb84c672aa/status.json).
- [Portable aggregate, per-process reports and screenshots](../../../reports/stage46c-f997eb6f703f4810846c6fcb84c672aa/portable-gui/aggregate.json).
- [Installed aggregate, per-process reports and screenshots](../../../reports/stage46c-f997eb6f703f4810846c6fcb84c672aa/installed-gui/aggregate.json).
- [Installer compile log](../../../reports/stage46c-f997eb6f703f4810846c6fcb84c672aa/compile.log),
  [install log](../../../reports/stage46c-f997eb6f703f4810846c6fcb84c672aa/install.log),
  [orchestration and exact commands](../../../reports/stage46c-f997eb6f703f4810846c6fcb84c672aa/run.py).
- CLI stdout/stderr and both runner logs are retained in that same evidence directory.

The final manifest and source verification confirm acceptance SHA256
`bf663c052c5fc506845ae431b2b1292994f3de9fb1cdbb929f947f1784e2104c`
and `matched=true`. The [Stage 4.5 report](stage4_5_report.md) reconciles the early
failed DPI attempt as preceding this correction. The leftover phrase
“now-invalidated prior frozen” in the [old build report](stage4_5_build_report.md)
contradicts its reconciled header; it does not invalidate the current independently
executed matrices. The old report was not edited.

## Parent preparation information and outstanding hardware work

The test plan records external convbin at
`C:/Users/user/Desktop/rtk2b/RTKLIB new/convbin.exe`, 1,332,736 bytes. A read-only
hash check by this task confirms current SHA256
`6d10e7c09ee918b296ed899cceadd502b9ee308bd7e618a59b24a953b66107c5`.
It was not executed or bundled. This current hash does not establish its historical
identity during the earlier November 17 run.

Prepared hardware roots are
[stage46cd-hardware-20261126-01](../../../reports/stage46cd-hardware-20261126-01/),
with separate F9P/X20P directories for runs, daily segments, manual/Auto RINEX,
evidence and profiles, as specified by the plan. They were not used for these mock
tests. Hardware testing subsequently used the X20P subtree as recorded below.
Actual convbin and RINEX were subsequently tested as recorded below;
Auto hardware operation remains NOT TESTED.

The existing baseline **443 tests: 442 PASS, 0 FAIL, 0 ERROR, 1 known SKIP** is
carried forward as prior evidence; the full suite was not rerun for this report.
Release/license/signing/SmartScreen gates from Stage 4.5 remain unchanged.

## Первое аппаратное испытание X20P — 300 секунд

Пользователь отдельно подтвердил ZED-X20P, COM7 и запись на 300 секунд.
Использован **установленный CLI**, не GUI и не исходники. Приложение:
`reports/stage46c-f997eb6f703f4810846c6fcb84c672aa/installed app/gnss-logger.exe`
относительно корня GNSS. Настройки приёмника не менялись. Отправлялись только
read-only MON-VER poll при диагностике и начале записи, VALSET/CFG не отправлялись.
Проверка Python fact-grounded опиралась на фактические JSON/хеши и повторный replay;
изменений Python-кода не потребовалось.

### Предварительная проверка

Инвентаризация: COM7, VID/PID `1546:01AB`, USB location `1-2`, serial отсутствует.
Открытие порта штатной диагностикой успешно. MON-VER: **ZED-X20P, HPG 2.11,
PROTVER 50.11**, software `EXT HPG 2.11 (c97ee1)`, hardware `000B0000`.
За 10 секунд: RAWX 10, SFRBX 426, checksum/decode errors 0, NMEA 395 сообщений
/ 24 935 байт, шаг RAWX 1 с, внутренних пропусков 0.
[Предварительная диагностика](../../../reports/stage46cd-hardware-20261126-01/X20P/evidence/preflight-01.json).

Перед записью свободно около 4.40 GB на C:. Read-only powercfg: AC sleep disabled,
DC sleep 1800 с. Настройки питания не менялись; фактическое подключение AC этим
опросом не подтверждалось. Запись завершилась без сна/разрыва потока.

Первый вызов record был отвергнут argparse до открытия порта (PID `01AB` без
префикса). Повторный вызов использовал явные `--vid 0x1546 --pid 0x01AB`.
Это ошибка записи аргумента команды оператора, не аппаратный сбой/повторная запись.

### Запись и результат

```text
record --output <X20P>/runs/timed300-01 --daily-root <X20P>/daily/timed300-01
  --port COM7 --model ZED-X20P --vid 0x1546 --pid 0x01AB --usb-location 1-2
  --seconds 300 --baud 115200 --expected-hz 1 --station X20P --sync-interval 1.0
```

`<X20P>` = `C:/Users/user/AppData/Local/GNSS/reports/stage46cd-hardware-20261126-01/X20P`.
Auto выключен: `--convert-config` не передавался. Длительность/Stop через GUI
не проверялись; запись завершена по таймеру CLI. Мониторинг шёл только по размеру
файла и checkpoint-событиям, без второго открытия COM7.

| Показатель | Факт |
| --- | --- |
| UTC начало / завершение финализации | 2026-11-26 08:25:34.767934 / 08:30:35.018757 |
| Run / attempt | `cc004892ba3b4c18bad5f11fadaa4e31` / `984f16d0a0cc4b93981b5065d510c06b` |
| Регистрация / manifest | `STOPPED_COMPLETE` / `STOPPED`, integrity `VERIFIED` |
| Exit / причина | 0 / `duration` |
| Received / written / synced | 2 608 417 / 2 608 417 / 2 608 417 байт |
| Pending / unarchived / reader errors | 0 / 0 / 0 |
| RAWX | 299 эпох, от 08:25:35.986 до 08:30:33.986 UTC |
| Интервалы | 298 × 1.000 с; gaps 0, estimated missing 0, nonmonotonic 0 |
| SFRBX | 12 487 |
| UBX checksum / decode errors | 0 / 0 |
| NMEA | 11 923 сообщения / 744 991 байт |
| Discarded / parser pending | 0 / 0 |
| Primary SHA256 | `f0ff2407d55600dd842fba810627561f07e9346c73f71f8d9df37c619c0e587e` |

299 эпох не означают одну потерянную эпоху: между первой и последней 298 секунд,
каждый внутренний интервал равен 1 с; таймер приложения и границы чтения не
совпадают с целыми GNSS-эпохами. Выход за deadline в отчёте 0.01248 с;
окончательная финализация включает закрытие и readback.

Поток смешанный: **NMEA сейчас не отключён**. `accounting.unclassified=744991`
совпадает с `diagnostics.nmea.bytes`; это не потеря байт. Первичный журнал
содержит весь поток. UBX-проекция: eligible/projected 1 863 426 байт;
opaque 744 991 байт, backlog/tail/pending 0, закрыто/проверено 2/2 сегмента.

Проекции:

| Файл | Размер | SHA256 |
| --- | ---: | --- |
| daily/timed300-01/X20P/2026/11/X20P_20261126.ubx | 1 863 072 | `341141224b24feb49d5e6ee2a8f79e1aec3769431e1544846de2709b2a1215da` |
| daily/timed300-01/X20P/undated/X20P_undated_001.ubx | 354 | `9fae698b70012ef53c7d506d803d806ec2b83128d2ed145515c3e231da98ef54` |

Offline replay первичного UBX: exit 0, тот же SHA256/размер, RAWX 299, SFRBX 12 487,
NMEA 11 923 / 744 991, checksum/decode/discarded/pending/gaps 0.
Это повторный разбор существующим декодером, не независимая реализация протокола.
Хеш файла отдельно пересчитан PowerShell и совпал с received hash/manifest.

Undated replay: MON-VER 1 + SFRBX 2, RAWX 0, checksum/decode/pending 0.
Диагностический replay возвращает exit 2 при отсутствии RAWX; это не ошибка
записи 354-байтного control-only сегмента. Конвертер не запускался, поэтому
фактический статус `SKIPPED` ещё **NOT TESTED**, не присваивается вручную.

Фазовые индикаторы: 36 460 измерений, invalid phase 22, half-cycle invalid 52;
locktime decrease 6, half-cycle validity changes 22, adjustment changes 1,
channel missing 13, observation gap 9, initial phase invalid 2. Это предупреждения
качества отдельных наблюдений, **не доказанные cycle slips**, не потеря RAWX-эпох
и не научная приёмка TEC/ROTI.

Доказательства:

- [Каталог попытки: report, manifest, events, receipts и первичный UBX](../../../reports/stage46cd-hardware-20261126-01/X20P/runs/timed300-01/cc004892ba3b4c18bad5f11fadaa4e31/attempts/984f16d0a0cc4b93981b5065d510c06b/).
- [Replay первичного потока](../../../reports/stage46cd-hardware-20261126-01/X20P/evidence/replay-timed300-01.json).
- [Replay undated](../../../reports/stage46cd-hardware-20261126-01/X20P/evidence/replay-undated-01.json).

**Вердикт первичной записи: PASS с предупреждениями о NMEA и фазовом слежении.**
X20P сценарии 1–4 подтверждены через установленный CLI (не через GUI); №6 частично
проверен файловым мониторингом, №16 частично — UBX/hash/replay без RINEX.
GUI Start/Stop/мониторинг, ручной Stop, настоящая конвертация/Auto/Cancel,
параллельность и остальные аппаратные сценарии **NOT TESTED**.
Для F9P все 16 сценариев **NOT TESTED**. Общая приёмка Stage 4.6c–d остаётся
**PARTIAL**. После этой первичной записи следующая запись и Auto не запускались;
настоящий convbin был запущен позднее по отдельному подтверждению ниже.

## Настоящий convbin: две последовательные конвертации сохранённой записи

Пользователь подтвердил продолжение offline-конвертации. COM7 не открывался,
новая запись не выполнялась. Применён тот же установленный CLI и внешний
`CONVBIN demo5 b34k`; SHA256 перед запуском повторно совпал с
`6d10e7c09ee918b296ed899cceadd502b9ee308bd7e618a59b24a953b66107c5`.
Использован строгий режим OBS+NAV, без `--allow-obs-without-nav`.

Первый вызов с `--input <корень вложенного daily-каталога>` завершился
`FAILED`, exit 1: `Directory contains no completed .ubx files`. Селектор CLI
сканирует только непосредственные файлы, не вложенные каталоги. До convbin вызов
не дошёл: `converter={}`, `segments=[]`. Свидетельство сохранено:
[ошибка выбора каталога](../../../reports/stage46cd-hardware-20261126-01/X20P/rinex-manual/timed300-01/conversion-4dd157c51031482c971266401f348d9e/conversion-4dd157c51031482c971266401f348d9e.json).
Это неверный выбор входа оператором при существующем нерекурсивном контракте,
а не ошибка convbin. Поведение селектора и ядро не менялись.

Для обоих штатных запусков создан отдельный
[TOML испытания](../../../reports/stage46cd-hardware-20261126-01/X20P/profiles/timed300-01.toml)
из существующего локального профиля: изменены только roots записи, daily и
результатов. Исполняемый файл, interval 1, timeout 1800, RINEX 3.02, G/R/E/C,
C/L/D/S и группы L1, L2/E5b, L5/E5a, L6 сохранены. Исходный локальный TOML
не редактировался. SHA256 профиля испытания:
`f3c44cc8bd11bbf7c279e21b8cc5f66983b349cae0409a1f51a021f28eebff6b`.

Одинаковая команда выполнена дважды последовательно:

```text
gnss-logger.exe convert --config <X20P>/profiles/timed300-01.toml
  --run-id cc004892ba3b4c18bad5f11fadaa4e31
```

| Проверка | Запуск 1 | Запуск 2 |
| --- | --- | --- |
| Operation ID | `790fed34454243af8d25408029ac3ff1` | `a7bd713615aa4788938d83e5cf141d95` |
| Итог | `SUCCESS_WITH_WARNINGS`, exit 0 | `SUCCESS_WITH_WARNINGS`, exit 0 |
| Ошибки операции/сегментов | отсутствуют | отсутствуют |
| Сегменты | 1 SUCCESS_WITH_WARNINGS + 1 SKIPPED | 1 SUCCESS_WITH_WARNINGS + 1 SKIPPED |
| OBS | 299 эпох, 1 578 414 байт | 299 эпох, 1 578 414 байт |
| OBS gaps / nonmonotonic | 0 / 0 | 0 / 0 |
| NAV | G=11, R=22, E=12, C=12; 29 256 байт | G=11, R=22, E=12, C=12; 29 256 байт |
| Сохранность предыдущего запуска | отдельный новый каталог | первый каталог не перезаписан |
| CONFLICT / оставшиеся `.convbin-*` | 0 / 0 | 0 / 0 |

Для control-only undated сегмента 354 байт оба раза получен
`SKIPPED`, `skip_reason=no_rawx_undated_control_only`, `args=[]`,
`outputs={}`, `published_outputs={}`. Он не передавался convbin, не создавал
пустых RINEX и не ухудшил общий статус. Статус не назначался вручную.

### Реальные наблюдения и соответствие времени

Штатный валидатор прочитал числовые OBS, а не только заголовок: 35 уникальных
спутников; фактические кодовые/фазовые сигналы G C1C/L1C, C2X/L2X, C5X/L5X;
R C1C/L1C, C2C/L2C; E C1X/L1X, C5X/L5X (также D/S).
Дополнительное чтение фиксированных полей OBS PowerShell подтвердило для
**каждого запуска 2691 GPS satellite-row** с четырьмя одновременно непустыми
ненулевыми C1C/L1C/C2X/L2X; такие двухчастотные code+phase пары есть во всех
**299 эпохах**. Это реальные измерения, не mock и не пустой OBS.

OBS объявляет шкалу GPS: от `2026-11-26T08:25:53.986000` до
`2026-11-26T08:30:51.986000`. RAWX в диагностике представлен в UTC:
08:25:35.986–08:30:33.986. Разница **18 с = GPS−UTC**, а не сдвиг/потеря данных.
Все 299 OBS timestamp сопоставлены с сеткой RAWX first UTC + 18 с + n×1 с;
RAWX сам имеет ровно 298 интервалов по 1 с и не имеет дубликатов/пропусков.
Следовательно, при interval=1 число и временной ряд эпох совпали полностью.
Два запуска — две копии одной записи: их эпохи не суммируются в 598.

Оба NAV структурно разобраны: 57 навигационных записей четырёх систем;
непустые числовые поля и полные строки. Это проверка формата/наличия навигации,
не научная оценка орбит или решения позиционирования.

### Предупреждения и публикация

В обоих запусках сохранены только ожидаемые предупреждения профиля:

```text
Requested source signals missing in OBS: C6I, E6B/E6X
Source RAWX signals outside the supported RINEX 3.02 profile: 3:7, 3:5
```

OBS содержит G/R/E; наличие BeiDou NAV не означает наличие BeiDou OBS.
Отсутствующие/неподдерживаемые сигналы не замаскированы; профиль и таблицы
сигналов не расширялись. Результат остаётся SUCCESS_WITH_WARNINGS, не FAILED,
не PARTIAL и не OBS_ONLY. Полнота по эпохам не означает полноту всех исходных сигналов.

Штатные operation JSON и `X20P_20261126.conversion.json` фиксируют источник,
SHA, аргументы/результат процесса, валидацию, published_outputs и fingerprints.
Отдельный новый recording manifest конвертацией не создаётся: исходный manifest
остаётся STOPPED / VERIFIED; авторитетные итоги конвертации — эти JSON.
Опубликованные файлы перечитаны и SHA256 вычислены отдельно:

| Файл | Запуск 1 SHA256 | Запуск 2 SHA256 |
| --- | --- | --- |
| OBS | `9234cb1b71f9586d3ed91b3c1bc6d9214b75100d662b50e7d7e2d21778504454` | `7d07d7784399cb4b88432e4902fc71d0ebc9a2276b0e470473f6c50673d21abb` |
| NAV | `48677aacb6e33532f5b31b96a62f8812e7aa77124606fe09004ecaf1f1badc6c` | `2839fb53055988936ad9909aa945c8b07a759f70c8a9286dcb46fd46c4e1f71f` |

Построчное сравнение OBS/NAV обнаружило отличие только PGM/RUN BY/DATE:
08:39:34 против 08:39:50 UTC; отсюда разные SHA, а не разные измерения.

- [Запуск 1: OBS/NAV и JSON](../../../reports/stage46cd-hardware-20261126-01/X20P/rinex-manual/timed300-01/conversion-790fed34454243af8d25408029ac3ff1/).
- [Запуск 2: независимые OBS/NAV и JSON](../../../reports/stage46cd-hardware-20261126-01/X20P/rinex-manual/timed300-01/conversion-a7bd713615aa4788938d83e5cf141d95/).

**Вердикт реальной ручной CLI-конвертации: PASS с сохранёнными предупреждениями.**
X20P №7 подтверждён через CLI, №16 подтверждён для этой короткой записи по
целостности UBX/наличию code+phase двух частот/эпохам OBS/структуре NAV и обоим
сегментам. Работа GUI с реальным convbin, Auto On/Off, Cancel настоящего процесса,
ручной Stop, параллельная запись, F9P и комплексные 30–60 минут — NOT TESTED.
Общий итог Stage 4.6c–d остаётся **PARTIAL**; commit/push не выполнялись.

## Отдельно разрешённая постоянная конфигурация X20P

После выявления отказа GUI-конвертации смешанного primary UBX пользователь
отдельно разрешил изменение USB-выхода X20P через COM7 и сохранение во Flash.
Это явное последующее исключение из начального запрета настройки оборудования,
а не автоматическое действие приложения.

Один VALSET записал 12 USB-ключей в RAM+Flash (mask 5), получен ACK;
значения RAM/Flash перечитаны и проверены. Остальные доступные настройки
не изменились. BBR отвечает NAK, не изменялся. Исходная конфигурация сохранена
до записи. Пассивный поток 30 с: RAWX=30, SFRBX=1281, NMEA=0.
После закрытия/повторного открытия COM7 штатная запись Logger 30 с:
RAWX=30, SFRBX=1216, NMEA=0, checksum/decode/gaps=0,
STOPPED_COMPLETE, VERIFIED, 192638 received/written/synced, pending/unarchived=0.
Один запрошенный MON-VER в начале записи — не периодическое сообщение.

[Полный отчёт, резервная копия и readback](../../../reports/x20p-usb-flash-20261126-01/report.md).
Подтверждено хранение во Flash; фактический power-cycle **NOT TESTED**.
Перезагрузка/отключение питания, настройка F9P и правки ядра не выполнялись.
Старые смешанные записи по-прежнему содержат NMEA. Общая приёмка остаётся PARTIAL.
