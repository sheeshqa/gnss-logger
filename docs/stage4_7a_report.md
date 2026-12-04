# Stage 4.7a — фиксация эталонов и воспроизводимые проверки

Дата: 2026-12-03. Основание: согласованный [план Stage 4.7](stage4_7_plan.md)
с уточнениями пользователя. Этап ограничен эталонами, тестовыми воспроизведениями
и инфраструктурой наблюдаемости; исправления 4.7b–f не выполнялись.

**Итог 4.7a — PASS: эталоны закреплены, воспроизведения готовы.** Это не PASS
исправлений S46-01…06: все они остаются открытыми.

## 1. Исходное состояние и границы

Исторический baseline Stage 4.6 — 443 / 442 PASS / 0 FAIL / 0 ERROR / 1 SKIP.
После отдельно порученного [4.7g](stage4_7g_implementation_report.md) рабочее
дерево уже содержит новое именование. Перед 4.7a выполнен новый полный прогон:
**499 тестов, 498 PASS, 0 FAIL, 0 ERROR, 1 известный SKIP, 388.743 с**.
Старый baseline не выдаётся за результат нынешнего состояния.

HEAD: `9633bfdbc0646ebe535e3c6bd7f4c94a87734749`. Это не идентификатор всех
изменений: существующий незакоммиченный 4.7g сохранён. Фактические SHA256
Python-модулей закреплены в [source-snapshot.json](../../../reports/stage47a-20261203-01/source-snapshot.json).
4.7a не изменял файлы приложения внутри `gnss_logger/`.

Не открывались COM, u-center и приёмники; настройки оборудования не менялись.
Рабочий convbin, пользовательский профиль, исходные UBX/OBS/NAV/manifest/JSON
не изменялись. TEC/ROTI, Google Drive, сборка EXE, commit/push не выполнялись.
Свободного места при старте около 1.50 GB: полных копий журналов и RINEX нет.

## 2. Эталоны и неизменность входов

Read-only инструмент [stage47a_evidence.py](../tools/stage47a_evidence.py)
собрал **91 существующий входной файл**: primary, receipts, range indexes,
manifest/report/events, сегменты, опубликованные OBS/NAV, JSON конвертации,
сохранённые аудиты, текущий профиль и бинарник конвертера. Проверены текущие
размеры/SHA256; где сохранён исторический fingerprint — проверено совпадение.
Для оставшихся файлов хеш фиксирует текущее состояние, не доказывает историю.

- [Inventory до](../../../reports/stage47a-20261203-01/inventory-before.json).
- [Inventory после](../../../reports/stage47a-20261203-01/inventory-after.json).
- [Сводка](../../../reports/stage47a-20261203-01/evidence-summary.json):
  `protected_inputs_unchanged=true`, `production_unchanged=true`, `passed=true`.

| Эталон | Размер, байт | Повторно вычисленный SHA256 |
| --- | ---: | --- |
| F9P primary, 24 ч | 315073796 | `42754b63e6d2b2510c95095f32959930ab7003eb885eeb489f060bfad8207e19` |
| X20P primary, заданные 20 ч | 416132806 | `86da806797682d18f06ba283f9bf8e0626965587de150f5e640b8183875954b6` |
| Внешний convbin demo5 b34k | 1332736 | `6d10e7c09ee918b296ed899cceadd502b9ee308bd7e618a59b24a953b66107c5` |

Путь рабочего convbin: `C:/Users/user/Desktop/rtk2b/RTKLIB new/convbin.exe`.
Он только хешировался, не запускался. Matching source commit бинарника и
историческая побайтовая копия TOML не установлены; settings/args в operation JSON
сохраняются как фактическая конфигурация прежнего запуска. Текущий TOML сам по
себе не доказывает его историческое содержимое.

## 3. Полные receipt-replay обоих журналов

Использован неизменный production TimeResolver, без запуска старых аналитических
`main()`. Каждый кадр получает monotonic_ns **первого исходного receipt, чей end
покрывает конец кадра**. Проверена непрерывность receipts и полное покрытие файла.
Скорость чтения файла не используется как время доставки.

| Результат | F9P | X20P |
| --- | ---: | ---: |
| RAWX | 86400 | 72000 |
| SFRBX | 2241472 | 2597060 |
| MON-VER | 1 | 1 |
| Всего кадров | 2327873 | 2669061 |
| Receipts | 176183 | 160525 |
| `gnss_discontinuity` | 7 | 0 |
| `arrival_gap_or_clock_jump` | 2 | 0 |
| `invalid_rawx_time` / reset | 1 | 1 |
| Время исполнения, с | 141.244 | 209.099 |

[F9P trace](../../../reports/stage47a-20261203-01/F9P-replay.json) полностью
совпала с сохранённой verification по сообщениям и всем десяти drops.
SHA256 последовательности ISO GPS-времён RAWX с `\n` после каждого:
`15e1ca5aaa73ef988b5d8e7e00b693e8d9a5ff84a047b3c5050feb6f6a6449a7`.

[X20P trace](../../../reports/stage47a-20261203-01/X20P-replay.json) — новый полный
receipt-replay; совпали сохранённые 72000 эпох. Один reset GPS Time:
`2026-12-01T14:06:32.002000`, offset 122279546. SHA256 временной последовательности:
`3e82e18e9100d259474bf36720945cc6ebde85d39ec573e07306ac690692c2a5`.

Ограничение: полный replay проверяет framing и использует действующий декодер;
это не независимая реализация UBX. SHA256 пересчитан для целых файлов; checksum
каждого кадра независимо перепроверена при извлечении коротких выборок, но
новая отдельная checksum-проверка всех кадров обоих primary не заявляется.

## 4. Малый корпус для последующих подэтапов

В [новом каталоге доказательств](../../../reports/stage47a-20261203-01/) сохранены:

- F9P: первые 120 RAWX и три коротких окна вокруг первого reset, первого
  задержочного `gnss_discontinuity` и первого TTL-сброса на SFRBX.
- X20P: первые 120 RAWX и короткое окно вокруг reset.
- Точные копии двух малых reset-сегментов — не восстановленные/изменённые данные:
  F9P 3196 байт (1 RAWX + 13 SFRBX), X20P 9112 байт (1 RAWX + 92 SFRBX).

Каждая primary-выборка имеет `*.provenance.json` с исходным путём, диапазоном
`[start,end)`, fingerprint и счётчиками; `*.receipts.json` сохраняет оригинальные
границы receipt, UTC и monotonic_ns, а локальные offsets отсчитываются от выборки.
Все кадры выборок проходят checksum, нет хвостовых байтов. Для целых reset-
сегментов связь с исходным primary сохраняется через прежние artifact/source_ranges
и projection-ranges, а не придумывается как один непрерывный диапазон.

[Reset provenance](../../../reports/stage47a-20261203-01/reset-segments.json):
F9P SHA `7cfd505624ad89b2e8c791052776c21493d9ce028f07735bfa016c62153d69c1`,
X20P SHA `44ffa0190147400693b7ed816b060cdf709981430648df431402397cd43586a8`.

Корпус реальных измерений **не добавлен в Git**: разрешение на распространение
не предполагается. В репозитории остаются воспроизводимые инструменты и
синтетические тесты; локальный корпус — внешняя зависимость offline-проверок.

## 5. Воспроизведения S46-01…06

Доказательства: [synthetic-probes.json](../../../reports/stage47a-20261203-01/synthetic-agent/synthetic-probes.json),
[conversion-references.json](../../../reports/stage47a-20261203-01/conversion-references.json).

| Пункт | Фактический результат 4.7a | Статус исправления |
| --- | --- | --- |
| S46-01 | GNSS 0/1/2 с + arrival 0/1/2 сохраняет generation 0; arrival 0/1/4.6078336 переводит в generation 1. SFRBX через 5.0107535 с от anchor сбрасывает привязку. Контроли reset/leap/invalid week/GPS week/UTC midnight сохранены. | OPEN, воспроизведён |
| S46-02 | Синтетический валидный OBS без NAV: строгий default отказывает без публикации; существующий явный opt-in публикует только OBS с incomplete-статусом. Два реальных reset-файла содержат по одной RAWX; исторические строгие операции имеют INCOMPLETE_NAVIGATION и пустые published_outputs. | OPEN; новая reset-only Auto-политика и суммарный учёт ещё не реализованы |
| S46-03 | X20P prefix содержит `3:4/5/7` (1560/1440/1560 наблюдений), а проверенные заголовки его опубликованных OBS содержат G/R/E. Сохранены 20 operation-reference записей двух запусков. | OPEN; однофакторные опыты перенесены в 4.7d |
| S46-04 | Реальный RecordController с синтетическим reader: 72 эпохи при expected=1 дают 1 RAWX-bearing сегмент; при 0.001 дают 72. Primary побайтово сохранён, unarchived=0. Auto: 1 активный + 32 ожидающих + 1 deferred, все 33 принятых обработаны; в summary нет восстанавливаемого списка ID отклонённого артефакта. | OPEN, воспроизведён |
| S46-05 | Вызов действующего GUI guard с инертными зависимостями отвергает CLOSED_COMPLETE сосед другой сессии под общим data-root; fingerprint артефакта проверен, start конвертации не вызван. | OPEN; это проверка ветви, не native GUI/аппаратный сеанс |
| S46-06 | Подготовлен readiness/PID trace синтетического прямого child: PID из payload равен Popen.pid; перед Cancel poll=None, после — reap подтверждён. | Инфраструктура готова; native convbin/fault matrix ещё NOT TESTED |

Дополнительные контракты Auto подтверждены отдельно: Off не отменяет текущее
и очередь, новые submissions отвергаются; Cancel current ставит токен только
текущему, 32 принятых последующих задания не теряются. Ёмкость RAM-очереди уже
ограничена; утверждение о её бесконечном росте не делается.

Для изоляции временной причины в projection-пробе capacity verifier увеличена
**только в тестовой фабрике** до 128: иначе быстрый unpaced fake-reader может
переполнить отдельную capacity-four очередь верификации. Production capacity,
политика и настройки не менялись; эта проба не измеряет производительность
обычной очереди на аппаратном потоке.

Уточнение относительно исследовательского плана: в новом воспроизведении
expected=0.001 все 72 RAWX-bearing файла имеют kind `UNDATED`, не `DAILY`.
Разбирать это как 72 достоверно датированных задания нельзя. Эталон сохраняет
и фрагментацию, и отсутствие подтверждённой привязки — исправление не должно
просто спрятать лишние части в недатированном потоке.

Child trace: PID 12048, синтетический base Python, SHA executable
`ea34f2b17bafae58479d70d99d55cb01df65400ded3a9465ba7f1c6637adf8bc`.
Cancel → возврат invoke: 0.0803404 с, после ожидания returncode=1,
`thread_alive=false`, `reaped=true`. Это **не native convbin** и не доказательство
выполнения его 5-секундного критерия. Время всей операции не ограничено этим числом.

## 6. Тестовая инфраструктура и красные цели

- [Синтетические probes](../tests/stage47a_synthetic.py) — никакого запуска при import.
- [6 baseline-проверок](../tests/test_stage47a_baseline.py) характеризуют текущий
  код и не являются приёмкой исправления: 6 PASS, 27.508 с.
- [3 проверки извлечения](../tests/test_stage47a_evidence.py): точность байтов и
  receipts, exclusive destination/лимит размера, отказ для плохой checksum —
  3 PASS, 0.176 с.
- [3 целевые регрессии](../tests/stage47a_acceptance_targets.py) запускаются
  **явно**, вне discovery `test*.py`. Получено **3 FAIL, 0 ERROR, 0 SKIP, 9.115 с**:
  задержка не должна менять generation; mismatch не должен создавать 72 файла;
  deferred должен иметь устойчивую идентичность. Нет `expectedFailure` или
  новых skip, маскирующих эти незавершённые требования.
- [Красный вывод](../../../reports/stage47a-20261203-01/synthetic-agent/acceptance-targets.txt)
  сохранён отдельно от зелёного baseline.

Первая версия projection-пробы дала 5 PASS / 1 FAIL из-за ошибки **нового
тестового счётчика**: `first_rawx_utc=None` у недатированных файлов не означает
отсутствие RAWX. Счётчик исправлен на фактический разбор кадров; production
не менялся. Первый вывод сохранён рядом с итоговым baseline, не затёрт rerun.

Финальный полный прогон после добавления девяти characterization/tooling тестов:
**508 тестов / 507 PASS / 0 FAIL / 0 ERROR / 1 прежний SKIP**, 335.986 с внутри
unittest; полный runner с discovery/snapshot — 339.039 с. Expected failures и
unexpected successes — 0. Прежний SKIP: `test_supplied_log_regression`,
поскольку пользовательский локальный log не распространяется с репозиторием.
Новых skip нет. Отдельные три красные цели не включены в эти 508 тестов.

[Полный лог](../../../reports/stage47a-20261203-01/regression-final.txt),
[машинный итог](../../../reports/stage47a-20261203-01/regression-final.json),
[SHA256 snapshot исходников и тестов](../../../reports/stage47a-20261203-01/regression-source-snapshot.json).
`snapshot_match=true`: Python-файлы приложения и тестов не изменились во время
финального прогона. Диагностика семи новых Python-файлов — без ошибок;
`git diff --check` — exit 0, только прежние предупреждения LF→CRLF.

## 7. Повторение и следующие gates

Использована существующая GUI venv, Python 3.15.1, без установки зависимостей.
В командах `python` означает её явный executable, а не поиск по PATH.

```text
python -B tools/stage47a_evidence.py --output <NEW_EVIDENCE_DIRECTORY>
python -B tools/stage47a_finish_evidence.py --output <EVIDENCE_DIRECTORY>
python -B -m unittest discover -s tests -p test_stage47a_*.py -v
python -B -m unittest discover -s tests -p stage47a_acceptance_targets.py -v
python -B tools/stage47a_regression.py --output <EVIDENCE_DIRECTORY>
```

Последняя красная команда должна завершаться ненулевым кодом на текущем
production; это ожидаемое доказательство незакрытых контрактов, не зелёная приёмка.
Запись итогового отчёта регрессии exclusive: повтор требует нового evidence-root
или отдельных новых имён, а не перезаписи прежнего лога.

Платформозависимые детали: direct child выбирается через `_base_executable`
с fallback на `sys.executable`, чтобы Windows venv launcher не подменял PID;
CLI-инструменты используют stdlib/pathlib/mmap, GUI guard опционален для
read-only probes. Linux x86-64/ARM64 не испытывались; перенос не выполнялся.

Открытые вопросы для следующих этапов: bounded удержание недатированных
диапазонов и версия time-policy; confidence частоты и durable deferred/resume;
идентичность reset-only Auto-политики и подсчёт опубликованных эпох;
совместимость сигналов X20P с экспортом; proof-of-closure для внешних/mixed
источников; native PID deadline и полная fault-injection матрица.
Ни один из этих пунктов не закрыт зелёными characterization-тестами.

**На 4.7b автоматически не переходим.** Следующий подэтап — согласованные
исправления времени и нагрузки Auto; научные ограничения фазы остаются отдельными
от дефектов регистратора. Установленная EXE по-прежнему не содержит будущих исправлений.
