# GNSS Logger architecture

[Documentation](index.md)

## Current architecture — 0.5.0.dev3

The application separates receiver I/O, acquisition/projection, conversion, application services and GUI presentation. The source CLI does not require Qt. There is no implemented Drive service or integrated TEC/ROTI computation.

| Layer | Current implementation | Responsibility |
| --- | --- | --- |
| Entry points | [CLI](../gnss_logger/cli.py), [GUI app](../gnss_logger/gui/app.py) | Argument parsing, command routing, optional Qt startup |
| Device access | [device](../gnss_logger/device/) | Identity, bounded read-only requests, port ownership and transport |
| Recording | [recording](../gnss_logger/recording/) | Primary journal, byte accounting, time policy/cadence, daily projection and versioned metadata |
| Application | [recording service](../gnss_logger/application/recording.py), [history](../gnss_logger/application/history.py), [Auto resume](../gnss_logger/application/auto_resume.py) | Backend orchestration and structured results shared with GUI |
| Conversion | [conversion](../gnss_logger/conversion/) | Source eligibility, external process execution, validation, publication, receipts and durable Auto work |
| GUI | [gui](../gnss_logger/gui/) | Recording/Conversion/History/Settings, coordinators, workers, preferences and separate TOML editing |

Acquisition has one receiver read path. GNSS measurement time determines continuity; delivery lag is diagnosed separately. The primary byte stream remains the provenance reference for projected ranges. Real reset/uncertain-time boundaries are not concealed by a display name.

```text
Receiver -> primary journal -> optional closed UBX projection
                                  |
                       eligibility + snapshot/provenance checks
                                  |
                       external convbin -> validation -> OBS/NAV + receipt
```

## Archive and identity

The [layout implementation](../gnss_logger/recording/layout.py) keeps UUID run/attempt/artifact identity in internal metadata and provides a separate user namespace. Confirmed station/model/session-UTC form the base name; segment indices belong to the run. Exclusive claims prevent name reuse after deletion; sessions and repeated conversion operations have separate collision handling.

With a separate output root, an owned session's RINEX directory mirrors its relative station/model/year/month/session path. When user-root equals output-root, RINEX is placed under the session's `rinex` directory. External and mixed conversion inputs use neutral `external`/`batches` namespaces; unknown acquisition metadata are not fabricated. Legacy UUID archives are not migrated.

Primary and projected UBX are different physical artifacts, even when they cover the same observations. The default retention policy remains `keep_all`; naming does not introduce another decorative copy. No collector, primary deletion or automatic Drive-based eviction is implemented. Primary-only recording is possible without projection but excludes current live Auto. See [the storage study](stage4_7h_report.md).

Manifest authority and matching ownership/path/hash/byte/range evidence govern eligibility; filenames and sidecars alone do not. User `session.json` and internal `layout.json` describe location, not independent proof of a successful terminal recording. History presents saved facts rather than re-hashing the entire archive on every view.

## Failures and supported recovery

Closed artifacts can be converted while recording continues; mutable/unsafe sources remain blocked. Auto has bounded admission and durable deferred state. Off, Cancel current and explicit resume are distinct operations. A verified execution ticket plus committed receipt/output evidence can recover finalization without duplicate publication; missing or ambiguous evidence remains fail-closed. This is not a general receiver reconnect or a working public `recover` CLI.

Primary publication can use verified same-volume moves rather than cosmetic copies; crash recovery is bounded by the recorded intent/ownership/fingerprint and does not silently repair all manifest mappings. [Naming acceptance](stage4_7g_acceptance_report.md), [fault/recovery acceptance](stage4_7f_report.md) and [candidate qualification](stage4_7i_report.md) define the tested boundaries.

## Historical architecture snapshot — 0.2.0

The Russian text below is retained as historical design context only. Statements about a future GUI/converter and old source paths describe 0.2.0, not the current application. They are not roadmap commitments or current installation instructions.

Физическое устройство не требуется для работы Replay/Mock, общего декодера и writer.

```text
software u-blox/
├── pyproject.toml
├── README.md
├── stage1_report.md
├── config/station.example.json
├── gnss_logger/
│   ├── __init__.py / __main__.py
│   ├── cli.py                  # serial (alias diagnose), replay, mock, ports
│   ├── engine.py               # общий pipeline и единственный read-loop
│   ├── sources.py              # Chunk, SerialSource, ReplaySource, lossless file_records
│   ├── mock.py                 # MockReceiver, независимые синтетические профили
│   ├── timebase.py             # RAWX→условный UTC и явный UTC-якорь
│   ├── diagnostics.py          # единый обработчик, snapshot, интервалы и качество
│   ├── device/
│   │   ├── ubx.py              # формирование, framing/checksum и декодеры
│   │   ├── transport.py        # COM и проверяемая отправка read-only
│   │   ├── requests.py         # allowlist, Probe, timeout/ACK/NAK/correlation
│   │   └── adapters/
│   │       ├── base.py         # контракт; apply_tec_profile отключён
│   │       ├── f9p.py          # отдельно описанный USB/RAM-поднабор
│   │       └── x20p.py         # поднабор из официального X20 HPG 2.02 JSON
│   └── capture/
│       └── writer.py           # UTCWriter, эксклюзивные сегменты, fsync, SHA-256
├── tests/
│   ├── test_diagnostics.py
│   ├── test_stage1.py
│   ├── test_saved_logs.py
│   └── fixtures/               # MOCK_f9p/x20p/midnight.ubx + synthetic sidecars
├── tools/validate_saved_logs.py # воспроизводимый интеграционный прогон без COM
├── docs/
│   ├── stage1.md               # первоначальное исследование (помечено историческим)
│   ├── protocol.md / adr-001.md / user-context.md / hardware-test.md
│   └── evidence/               # фактические тесты и результаты пользовательского файла
├── data/                       # исходный пользовательский файл, исключён из Git
└── reports/                    # отчёты, копии и сегменты проверок, исключены из Git
```

Поток: Source → engine → точная capture/UTCWriter + Diagnostics/UBXParser → Probe.
Replay использует тот же framing для выделения исходных записей, затем общий обработчик.
Logged polls не являются ответами. Запросы читаются из того же входящего потока, отдельного
потока чтения конфигурации нет. Приёмник не настраивается при старте/остановке локальной записи.

Адаптеры: `detect`, `inspect_configuration`, `validate_tec_profile`, `apply_tec_profile`,
`start_stream`, `stop_stream`. Применение профиля отключено. Валидация пока извлекает только
доступные значения поднабора; это не научная сертификация TEC. Unknown model сохраняет
данные и общую UBX-диагностику, но не получает конфигурационных запросов.

Один сеанс/один владелец COM. Mock не импортирует и не открывает физические порты.
CLI не содержит GUI; будущий UI будет общаться с worker через IPC.

## Следующие компоненты (ещё не реализованы)

```text
capture/worker.py, scheduler.py, recovery.py       # worker process, schedule, reconnect
storage/database.py, manifest.py                  # SQLite и транзакционные очереди
conversion/convbin.py, validation.py               # demo5 b34k audit, RINEX 3.02
upload/auth.py, drive.py, queue.py                 # OAuth, resumable, retry
ui/app.py, models.py                              # после аппаратного CLI-теста
```

Будущие состояния сегмента: recording → closed → converting → validated → uploading → uploaded,
с ошибкой и этапом повтора в БД. Исходный UBX сохраняется. При разрыве/перезапуске — новый
сегмент, без молчаливого склеивания. Текущее сохранение sidecar и JSON ещё не транзакционное.
Второй независимый приёмник подключается после стабильного одиночного сеанса.
