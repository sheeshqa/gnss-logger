# Stage 4.7i — итоговая регрессия и кандидатная Windows-поставка

Начало: 2026-12-11. Разрешены все шесть шагов плана, включая отдельную сборку
GUI/CLI/ZIP/setup и изолированную install/update/uninstall-проверку.
Статус на 2026-12-14: **кандидат собран; build/mock-проверки PASS; 4.7i не принят**.
Сохраняется 1 FAIL полной регрессии (GUI shutdown deadline); готовая поставка
предназначена для частной диагностики, не для принятого production-релиза.

## Кандидат и границы

Приложение/Python metadata: `0.5.0.dev3`; Windows private package: `0.5.0.47`.
Основа: commit `efb75bd` и явно зафиксированные изменения подготовки версии.
[Состав и известные ограничения](stage4_7_release_notes.md).
S46-03 production BeiDou открыт; converter/profile/receiver config неизменны.
keep_all сохраняется. Drive, retention GC, Linux/ARM64 и hardware исключены.

## Последовательность

1. Source snapshot, версии, protected input audit.
2. Полная регрессия; baseline 673 / 672 PASS / 1 прежний SKIP.
3. Source native GUI matrix 100/125/150% + restart, а также сквозные integration
   tests записи/Auto/History/repeat из полной регрессии.
4. Fresh isolated build environment, pinned offline wheels, полный freeze (не
   reuse старого payload), новая внешняя output directory, GUI/CLI/ZIP/setup/SHA.
5. Frozen native GUI matrix вне AppRoot и без Python в PATH; CLI; packaging
   tests; isolated install/update/uninstall и сохранность sentinels/ярлыков.
6. Итоговый protected audit, source/build hashes, ограничения и пути артефактов.

## Предварительная проверка ресурсов

На старте C: около 590 МБ свободно — недостаточно для отдельной build-среды,
полного freeze и нескольких install payloads. R: — сетевой `Receivers`, не
выбран автоматически. Запрошено освобождение 3–5 ГБ на C: или другой локальный
каталог. Это ограничивает сборку, но не мешает первым проверкам исходников.
Существующие архивы/старые сборки ради места не удаляются.

## Выполненные проверки и обнаруженные отклонения

### Первый полный прогон

Доказательства: `../../../reports/stage47i-acceptance-20261211-01/`.
Результат: **673 теста, 670 PASS, 2 FAIL, 0 ERROR, 1 известный SKIP**.
Снимок production/test-кода не менялся во время прогона. Это не успешная
регрессия и не основание объявлять поставку принятой.

1. GUI integration refusal-сценарий превысил прежний 20-секундный предел
   ожидания завершения записи. В отдельном повторе предел был превышен уже
   при начальном ожидании RAWX, затем при shutdown; тестовый файл временно
   оставался занят. Runner впоследствии завершился. Причина нестабильности
   не установлена; сроки ожидания и проверки не ослаблялись.
2. Параллельные операции конвертации иногда отвергали собственный безопасный
   каталог как выход за namespace. Контролируемое повторение дало 4 отказа
   из 20. На Windows `Path.resolve()` возвращал для потомка форму
   `\\?\C:\...`, а корень оставался `C:\...`; проверка принадлежности
   ошибочно считала эквивалентные пути различными. Symlink/junction отсутствовали.

Исправлена только нормализация эквивалентных Win32 drive/UNC-представлений
при сравнении namespace. Проверки junction/symlink и действительного выхода
за корень сохранены; device/GLOBALROOT-префиксы не нормализуются в обычные пути.
Добавлены три регрессионные проверки; до исправления воспроизведён отказ
на extended path, после исправления новые проверки и 20 повторов параллельной
конвертации прошли. Существующие реальные Windows junction-тесты также прошли.
Полный набор после добавления проверок содержит 676 тестов; второй прогон
сохранён в `../../../reports/stage47i-acceptance-20261211-02/`.

### Второй полный прогон после исправления namespace

**676 тестов, 674 PASS, 1 FAIL, 0 ERROR, 1 известный SKIP**;
593.166 с по внешнему runner. Снимок production/test-кода совпал до и после
прогона. Три новые проверки и тест параллельной конвертации прошли.

Единственный FAIL:
`test_stage44_integration.IntegrationTests.test_manual_recording_and_shutdown_are_independent`,
строка 225: ожидание одновременно `recording.shutdown_complete` и
`window.conversion_coordinator.shutdown_complete` превысило прежние 20 секунд.
Это другой участок того же сценария, чем начальное ожидание RAWX в отдельном
диагностическом повторе. Нельзя объявить причину установленной или заменить
этот результат успешным native mock smoke. Тестовые deadlines не изменялись.
Runner полностью завершился с exit code 1; новые повторные прогоны ради PASS
не запускались. Необходимы отдельная диагностика shutdown и успешная полная
регрессия перед принятием поставки.

### Native GUI из исходников

`../../../reports/stage47i-source-gui-20261211-01/aggregate.json`:
**PASS, 6 процессов, exit code 0** — write/read-restart при масштабах
100%, 125%, 150%. Проверены native Windows Qt, восстановление настроек,
mock-сценарии, навигация, закрытие и отсутствие обращения к реальному serial
или native converter. Это не аппаратная приёмка и не замена полной регрессии.
Просмотрены реальные screenshots четырёх разделов при минимальном размере:
элементы доступны через scroll areas, но длинные заголовки/строки требуют
горизонтальной прокрутки; не заявляется отсутствие обрезания в самом viewport.

### Упаковка и сохранность

Состояние на 2026-12-11: шесть тестов `packaging/test_build.py` — PASS. `git diff --check` — без ошибок
whitespace. Перед каждым полным прогоном подтверждено совпадение 93 защищённых
файлов с прежним inventory; итоговая проверка после второго прогона выполнена
позднее и приведена ниже.
GUI/CLI freeze, portable ZIP, setup, запуск без Python в PATH и installer
lifecycle пока **не выполнены** из-за недостатка свободного локального места.
Готовой поставки и её SHA256 пока нет. Коммит и push не выполнялись.

## Решение по приёмке на 2026-12-11

**4.7i не принят.** Состав кандидата и release notes подготовлены, исходный
native GUI smoke и проверки упаковки успешны. Приёмку блокируют один FAIL
полной регрессии и отсутствие места для отдельной build-среды. На последней
проверке C: свободно 578433024 байта (около 552 МиБ); запрошено 3–5 ГБ либо
другой локальный каталог. Сетевой R: без выбора пользователя не используется.

После завершения второго прогона независимая итоговая проверка подтвердила:
**93/93 защищённых файла неизменны**, исходники совпадают с regression snapshot.
Машинный результат — `../../../reports/stage47i-acceptance-20261211-02/audit-after.json`.
Он намеренно не объявляет стадию принятой даже при неизменных данных.

Следующий порядок: установить и устранить причину GUI shutdown deadline без
ослабления контракта; повторить полную регрессию; после подготовки места создать
отдельную build-среду, собрать и проверить GUI/CLI/ZIP/setup; затем завершить
этот отчёт фактическими путями и SHA256. BeiDou S46-03 остаётся открытым.

## Продолжение сборки 2026-12-14

Пользователь освободил место и явно запросил продолжение сборки. На старте
свободно 17059418112 байт. Ограничение по месту снято; предыдущий GUI shutdown
FAIL не снят. Сборка выполняется как диагностический private-evaluation кандидат,
а не как принятый релиз; предупреждение включено в поставляемые release notes.

- Сравнение с snapshot второго полного прогона: **156 Python-файлов, 0 изменений**.
- Перед сборкой **93/93 защищённых файла** совпали с эталоном. Evidence:
  `../../../reports/stage47i-build-audit-20261214-01/protected-before.json`.
- Создана новая изолированная среда
  `../../../.venv-build-stage47i-20261214/`, CPython 3.15.1,
  `include-system-site-packages=false`.
- Установлены 10 закреплённых зависимостей из сохранённых wheels, `--no-index`
  и `--require-hashes`; основная среда не менялась.
- SHA256 ISCC 6.7.4 совпал с ранее проверенным
  `f02fa0e5f237b47d7ed1edae9b991866ec94fe02af61eb6a73e94f92fe8e0604`.
- Запущен полный freeze без переиспользования предыдущих EXE в новый каталог
  `../../../reports/stage47i-build-20261214-01/`, версия пакета `0.5.0.47`,
  приложения `0.5.0.dev3`.

Результаты сборки, portable/frozen smoke и изолированного installer lifecycle
приведены ниже. Существующее установленное
приложение, архивы, receiver config, профиль RINEX и рабочий convbin не меняются.

### Сборка и portable CLI — фактические результаты 2026-12-14

Полный freeze и компиляция Inno Setup завершились с exit code 0.
`BUILD_COMPLETE.txt` создан; `source-verification.json`: `matched=true`,
изменений build inputs нет. Не использовались старые EXE/runtime.

| Файл в `reports/stage47i-build-20261214-01/` | Размер, байт | SHA256 |
| --- | ---: | --- |
| [GNSSLogger-portable.zip](../../../reports/stage47i-build-20261214-01/GNSSLogger-portable.zip) | 49536734 | `fc6ce8eb56235b871698377dad46586cc988802cd6f553e30ca144aea0c67b4d` |
| [GNSSLogger-0.5.0.47-setup.exe](../../../reports/stage47i-build-20261214-01/GNSSLogger-0.5.0.47-setup.exe) | 32652856 | `ab281df0d3212dc892568934697481b19d59141860d734cdab2bdc0f84387fe6` |

GUI и CLI находятся в `dist/GNSSLogger/` внутри каталога сборки. Manifest
содержит версии приложения `0.5.0.dev3`, пакета `0.5.0.47`, toolchain, git HEAD,
relative source/payload hashes. SHA256 manifest:
`1f2faa7e52c2a8ca812a4e2dff152a45cf2531ba47821289bd5af44acccde990`.
convbin в комплект не входит. PE subsystem: GUI=2 (windowed), CLI=3 (console).

Portable ZIP проверен на CRC/безопасные уникальные пути, распакован в новый
`../../../reports/stage47i-portable-20261214-01/`; все 218 файлов, включая
manifest, проверены относительно исходного payload/manifest. Четыре CLI-проверки
из постороннего cwd с `PATH=C:\Windows/System32;C:\Windows`, без PYTHONHOME и
PYTHONPATH: `--version`, `--help`, `mock --profile f9p`, `mock --profile x20p` —
**PASS, exit code 0**. Mock-отчёты явно simulated/synthetic, без ошибок и physical
connection. LOCALAPPDATA/session-dir направлены в синтетические каталоги.
Evidence: `../../../reports/stage47i-portable-20261214-01/portable-cli-validation.json`.

В новой build-среде повторно прошли **6/6 packaging tests**;
`../../../reports/stage47i-build-audit-20261214-01/packaging-tests.json`.
Это не повтор полной регрессии и не снятие ранее зафиксированного FAIL.

### Frozen GUI из распакованного portable ZIP

`../../../reports/stage47i-frozen-gui-20261214-01/aggregate.json`:
**PASS, 6/6 запусков**, write/read-restart при 100%, 125%, 150%.
EXE запускался вне AppRoot из каталога с Unicode/пробелами, только с Windows и
System32 в PATH, без PYTHONHOME/PYTHONPATH и внешних Qt plugin paths.
Во всех процессах exit code 0, `serial_open_calls=0`, `subprocess_calls=0`,
`shutdown_complete_all_four=true`. В read-фазах подтверждён restart настроек.
Сохранены реальные screenshots четырёх разделов для каждого запуска;
просмотрены запись/конвертация при 100% и история/настройки при 150%.
Ограничение минимального окна и горизонтальной прокрутки остаётся прежним.

Эти результаты относятся к изолированному native mock smoke, не к аппаратной
записи, native convbin, чистой Windows без установленного Python или снятию
отказа полного integration-набора. Пользовательские prefs не использовались
как место сохранения тестовых настроек; mock roots находились в GNSS-GUI-MOCK.

### Изолированный installer lifecycle

`../../../reports/stage47i-install-20261214-01/validation.json`: **PASS**,
runner exit code 0. Исходный payload перекомпилирован под отдельный AppId
`GNSSLogger-Test-c8b55aed59b747e59e960f37a7658166` и такую же отдельную группу
ярлыков, без изменения production registration/установленной копии.

- Установка `0.5.0.47`, обновление `0.5.0.48`, удаление — exit code 0.
- `0.5.0.48` — только версия installer upgrade fixture с **тем же** payload,
  не отдельная поставка приложения.
- Зарегистрированные версии проверены; установленный CLI `--help` — exit 0
  с PATH только System32.
- С удерживаемым GUI либо CLI mutex установка и удаление отвергнуты
  (exit code 1), без принудительного завершения приложения.
- Шесть внешних синтетических sentinels (prefs, TOML, UBX, OBS, internal,
  archive) сохранили SHA256 на каждом шаге. Неизвестный пользовательский файл
  внутри тестового AppRoot также сохранён после uninstall.
- Тестовые ярлыки удалены; production shortcuts before/after совпали
  (на данном хосте такая группа отсутствовала).

Готовый production-AppId setup не устанавливался поверх настоящего приложения:
проверен тот же installer script/payload с изолированной тестовой идентичностью.
Сам готовый setup имеет Authenticode status `NotSigned`. Публичный релиз и
clean-machine acceptance не заявляются.

Дополнительно тестовый пакет повторно установлен под тем же изолированным
AppId. Все установленные payload-файлы совпали с manifest. Native GUI smoke
**6/6 PASS** выполнен непосредственно из установленного AppRoot, с теми же
100/125/150%, write/read и отсутствием Python в PATH.
[Installed GUI aggregate](../../../reports/stage47i-installed-gui-20261214-01/aggregate.json).
Затем повторный uninstall прошёл с exit code 0; в обеих registry views HKCU/HKLM
тестовый uninstall key отсутствует, оба EXE и тестовые ярлыки удалены,
sentinels/неизвестный пользовательский файл сохранены, production shortcuts
неизменны. [Дополнительный lifecycle](../../../reports/stage47i-install-20261214-01/installed-gui-lifecycle.json).
Принудительное завершение пользовательских приложений не выполнялось.

### Итог проверки сборки 2026-12-14

[Машинный итог](../../../reports/stage47i-build-audit-20261214-01/acceptance-final.json):
`build_smoke_passed=true`, **93/93 защищённых файла неизменны**, production/test
snapshot совпадает со вторым полным прогоном, build inputs совпадают со снимком
перед freeze. Исходный и распакованный payload после запусков не изменились;
SHA256 ZIP/setup повторно подтверждены. Контрольный список:
[SHA256SUMS.txt](../../../reports/stage47i-build-20261214-01/SHA256SUMS.txt).
После проверок работающих тестовых GUI/CLI процессов не обнаружено.

| Пункт 4.7i | Фактический результат |
| --- | --- |
| Состав версии и ограничения | Зафиксированы; production BeiDou S46-03 открыт |
| Полная регрессия | 674 PASS / 1 FAIL / 1 SKIP из 676; **не принята** |
| GUI исходников | Native mock matrix PASS; shutdown integration FAIL остаётся |
| Новая изолированная сборка | GUI, CLI, ZIP, setup, versions/SHA256 — готовы |
| Проверки поставки | 6 packaging, 4 portable CLI, 6 portable GUI, 6 installed GUI; изолированный install/update/uninstall — PASS |
| Отчёт и release notes | Обновлены, ограничения включены в поставку |

**Этап 4.7i в целом не завершён:** необходимо определить и устранить причину
превышения GUI shutdown deadline, получить успешную полную регрессию и затем
пересобрать кандидат при любых изменениях входных файлов. 2026-12-14 полный
набор не повторялся; результаты mock-проверок не переименовывают предыдущий
FAIL в PASS. Ограничение дискового места снято. Фиксация кандидата коммитом
не означает завершения приёмки 4.7i; push требует отдельного поручения.
