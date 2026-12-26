# Changelog

Все значимые изменения фиксируются в этом файле.
Формат: [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Changed

- Первый alpha-кандидат Allonym: пакет, Python-импорт и основная команда
  называются `allonym`. Команда `pgw` сохраняется для совместимости.
  Детектор может пропустить чувствительные данные, поэтому проверяйте
  подготовленный текст перед отправкой внешнему сервису (#567, #574).

- CLI (#122, ADR-122): help, usage display metavars, human stdout/stderr,
  JSON `error.message` and catalog summaries now default to English. This breaks
  scripts matching Russian prose; use supported machine codes/JSON structure or
  `pgw --describe`. Commands, options, token grammar, exit codes and JSON schema
  versions remain unchanged. No runtime language switch is introduced.

<!-- issue-86-spdx-license-metadata -->
- packaging: license metadata мигрирована на PEP 639: `project.license` теперь
  содержит SPDX-выражение `MIT`, файл объявлен через
  `project.license-files = ["LICENSE"]`, а устаревший MIT license classifier
  удалён. Минимальная версия build backend повышена до
  `setuptools>=77.0.3`; boundary cell использует точный пин `77.0.3`.
  Build gate проверяет `License-Expression`, `License-File`, отсутствие legacy
  metadata и целевых deprecation warnings, а также размещение LICENSE в корне
  sdist и в `*.dist-info/licenses/LICENSE` внутри wheel. Runtime Python matrix,
  production-код и наблюдаемая версия `0.5.0` не изменены (#86, ADR-86).

<!-- issue-81-single-source-version -->
- packaging: версия дистрибутива больше не дублируется вручную. Единственный
  источник — строковый литерал `__version__` в `src/privacy_gateway/__init__.py`;
  `pyproject.toml` объявляет `dynamic = ["version"]` и получает значение через
  `[tool.setuptools.dynamic]` `version = {attr = "privacy_gateway.__version__"}`.
  Статическое `project.version` удалено. Наблюдаемая версия остаётся `0.5.0` во
  всех режимах: editable install, wheel, sdist и wheel, собранный из sdist.
  Публичный `__version__` остаётся строкой в `__all__`, CLI-контракты, форматы
  артефактов и их версии не изменены; версия пакета в артефакты не
  сериализуется. Runtime-зависимости не добавлены, metadata lookup в import-путь
  не введён. Release теперь правит одну строку в коде, но требует повторного
  `python -m pip install -e ".[dev]"` для обновления metadata
  editable-установки (#81, ADR-81).

- prepare: preflight при `overwrite=False` ориентирован на занятость path entry
  (`os.path.lexists()`), а не на существование цели ссылки. Занятое целевое имя
  `prompt.txt` / `route.json` / `manifest.json` — включая broken symlink —
  блокирует публикацию до первой записи; существующая запись не заменяется.
  `overwrite=True`, порядок публикации, текст сообщения, CLI-префикс и код 3 не
  изменены. Strict no-clobber не заявляется, TOCTOU остаётся (#63, #64).
- prepare: при `overwrite=False` публикация артефактов больше не заменяет
  path entry, созданный конкурентным процессом после preflight. Введён общий
  примитив `privacy_gateway.publish.publish_temp()`: POSIX `os.link(temp,
  target)` + best-effort `os.unlink(temp)`, Windows `os.rename(temp, target)`.
  При `overwrite=True` семантика `os.replace` и порядок публикации #45 не
  изменены. Fallback на `os.replace` при `overwrite=False` отсутствует
  (fail closed). Коллизия имени даёт BLOCKED и код 3; `EPERM` на файловых
  системах без hard links и `PermissionError` при sharing violation в BLOCKED
  не мапятся. Поздняя коллизия оставляет набор незавершённым: ранее
  опубликованные артефакты не откатываются, `route.json` не публикуется
  (#64, ADR-64).
- CI: wheel и sdist собираются в каждой cell exact CI matrix, версия
  дистрибутива сверяется в чистом окружении, нижняя граница backend поднята
  до `setuptools>=70.1` (#85).

## [0.5.0] — 2026-08-27

### Corrections

- Уточнено: cleanup временного plaintext-файла при отказе restore заявлен как
  best-effort — при отказе `unlink` со стороны ОС файл может остаться (#44, #71).
- CI matrix расширена до Python 3.11 и 3.12 на ubuntu-latest и windows-latest —
  exact CI приведён в соответствие с `requires-python >=3.11` и classifiers (#71).
<!-- issue-47: cli-contract -->
- v0.3.0 и ADR-22 заявляли CLI-команду `pgw key delete`; она не входила в
  parser/dispatch ни в одном выпуске. Поддерживаемые подкоманды `pgw key`:
  `create`, `status`, `rotate`. Библиотечная `keystore.delete_key()` остаётся
  функцией библиотеки и не является CLI-командой (#47, #42, ADR-47).
- ADR-22 обещал код 1 при повторном `pgw key create`; shipped-поведение —
  код 3. Контракт кода 3 сохранён, формулировка ADR исправлена датированным
  дополнением (#47, ADR-47).
- Строгий отказ по токенам `pgw restore` использует выделенный код 5 (ADR-21);
  формулировка `docs/SECURITY.md`, обещавшая код 3, исправлена (#47, ADR-47).
- Исторические разделы CHANGELOG и release notes v0.3.0 не переписаны:
  ошибочные обещания сохранены и снабжены датированной erratum.

### Security

<!-- issue-66: retention-wording -->
- Уточнена формулировка bounded retention после #46: штатный API
  (`keystore.get_all_keys()`) немедленно ограничен `[active, retired]`, а
  физический `fernet_key_retired` сокращается до одного ключа только
  после успешной явной ротации с завершённым prune (#66, #46, ADR-46).
- Снято чрезмерное обещание, что компрометация keyring раскрывает
  максимум два ключа: до physical prune legacy- или partial-failure
  история остаётся в backend и доступна субъекту с прямым доступом.
- Зафиксировано фактическое поведение verification failure: смена active
  не откатывается, физический retired-entry содержит два ключа, текущее
  и предыдущее поколения читаются, безопасный retry приводит к bounded
  physical state (#66).
- `prepare` при `overwrite=False` проверяет полный набор целевых артефактов —
  `prompt.txt`, `route.json` и `manifest.json` — одной проверкой до первой
  операции записи (#48, аудит #42, ADR-48). Ранее одиночный существующий
  `manifest.json` не блокировал запуск и заменялся атомарной публикацией #45,
  то есть ранее валидный артефакт терялся без предупреждения. При отказе
  preflight существующие файлы сохраняются побайтово, отсутствующие не
  создаются, `save_manifest` и `_write_atomic` не вызываются, временные файлы
  не появляются.
- Проверка коллизий остаётся best-effort: между preflight и публикацией
  сохраняется race, строгий no-clobber при конкурентном писателе не
  заявляется (ADR-48). Каталог по целевому имени блокирует запуск, broken
  symlink — нет; semantics `Path.exists()` едины для трёх артефактов.
- Защита `RestoreContext.discard` от поддельного и изменённого контекста
  (#43, ADR-34). Удаление рабочего каталога выполняется только после
  подтверждения владения: доверенная база из конфигурации фасада, canonical
  containment по компонентам пути, отказ следовать symlink и junction, маркер
  владения `.pgw-owner` с совпадающим handle, HMAC-SHA256 на секрете владения
  и повторная сверка идентичности каталога перед удалением. При любом отказе
  проверки не удаляется ничего.
- Проверка владения не обращается к хранилищу ключей: освобождение ресурсов
  остаётся возможным после `pgw key rotate` и вызова
  `keystore.delete_key()`.
- Перед рекурсивным удалением рабочий каталог отцепляется от исходного имени,
  а identity закреплённого корневого объекта и маркер владения проверяются
  повторно (#43, дополнение ADR-34).
- Рекурсивное удаление не начинается от неподтверждённого непустого дерева:
  корневой workspace закрепляется descriptor (Linux) или handle (Windows),
  обход начинается от закреплённого объекта, а имена детей разрешаются
  относительно закреплённого родителя в принятой модели угроз. Если
  закрепление нельзя доказать, операция завершается fail closed; допустим
  остаточный каталог `.pgw-quarantine-*` (#52, #54, дополнения ADR-34).
  Гарантия не распространяется на same-identity процесс с прямым доступом
  внутрь workspace. Ранее подмена quarantine-имени перед началом обхода могла
  привести к удалению подставленного каталога.
- Секрет владения на границе удаления сравнивается с секретом, на котором
  проверен код аутентичности контекста, через constant-time comparison; ранее
  в ветви без `dir_fd` проверялось только наличие маркера с совпадающим
  `handle` (#52).
- Временный файл `.pgw_restore_*.tmp` с восстановленным plaintext удаляется при
  любом неуспешном исходе `write_restored`, включая отказ `os.replace` после
  успешной записи (#44, аудит #42). Ранее cleanup охватывал только запись, и
  при отказе публикации plaintext оставался на диске рядом с destination.
  Имя временного файла сохраняется до конца операции, удаление выполняется в
  `finally` и покрывает подготовку каталога, `mkstemp`, `fdopen`, запись,
  закрытие потока и `replace`; после успешного `replace` уже опубликованный
  destination не удаляется. Дескриптор закрывается до `unlink`, поэтому cleanup
  работает и на Windows. Если сама операция `unlink` отклонена ОС, временный
  файл может остаться: первичная ошибка записи не маскируется и не подменяется,
  абсолютная гарантия удаления не заявляется.
- При отказе `os.fdopen` сырой файловый дескриптор временного файла закрывается
  явно и больше не утекает до конца процесса (#44).
- `manifest.json` публикуется атомарной заменой: полное содержимое
  сериализуется, пишется во временный файл `.manifest-*.tmp` в каталоге
  назначения и публикуется одним `os.replace` (#45, аудит #42, ADR-45).
  Ранее `save_manifest` выполнял прямой `Path.write_text`, поэтому наблюдатель
  мог увидеть пустой или частично записанный манифест, а отказ записи
  уничтожал ранее валидный файл. Теперь при отказе сериализации, `mkstemp`,
  `fdopen`, записи, закрытия потока или `replace` существующий манифест
  сохраняется побайтово, а при отсутствующем адресате новый файл не
  появляется. При отказе `os.fdopen` сырой дескриптор закрывается явно.
  Дескриптор закрывается до `unlink`, поэтому cleanup работает и на Windows.
  Если сама операция `unlink` отклонена ОС, временный файл может остаться:
  первичная ошибка не маскируется, абсолютная гарантия удаления не
  заявляется. `fsync` файла и каталога не выполняется — crash durability не
  обещается; атомарна публикация одного файла, а не всего набора артефактов
  `prepare`.
- Ограничена глубина хранения retired-ключей: `keystore.get_all_keys()` возвращает не более двух ключей `[active, retired]` без дублей, а `rotate_key()` после подтверждённой смены активного ключа удаляет историю глубже одного поколения (#46, #42, ADR-46). До исправления после трёх ротаций были доступны четыре ключа и расшифровывались манифесты всех поколений, что расширяло blast radius компрометации keyring. Манифесты старше одного retired поколения больше не читаются штатным API; ротация является destructive operation для глубокой истории, backup или export key material не предусмотрены. Чтение, `pgw key status`, restore и импорт модуля key material не удаляют.

### Changed

- CLI `prepare`: сообщение об отказе при `overwrite=False` перечисляет теперь
  и `manifest.json` в детерминированном порядке `prompt.txt, route.json,
  manifest.json` (#48). Форма фразы, префикс `BLOCKED: `, пустой stdout и код
  завершения 3 не изменились; `--overwrite`, argparse и семантика
  `routing_cfg.overwrite` не затронуты.
- Порядок публикации артефактов #45 не изменён единым preflight и закрыт
  тестами: `manifest.json` → `manifest_sha256` → `prompt.txt` → `route.json`.
- **Ломающее изменение.** `CONTEXT_FORMAT_VERSION` изменён с `1` на `2`.
  Контексты восстановления, сериализованные версией `0.4.0`, больше не
  принимаются: `RestoreContext.from_token` поднимает `RestoreError`.
  Обоснование и политика совместимости — ADR-34.
- Рабочий каталог операции содержит служебный файл `.pgw-owner` с правами
  только для владельца.
- Порядок публикации артефактов `prepare` не изменён и закрыт
  характеризационными тестами: `manifest.json` → `manifest_sha256` →
  `prompt.txt` → `route.json`. Завершающим маркером набора остаётся
  `route.json`, который связывает набор через `manifest_sha256` (#45).
- Опубликованный `manifest.json` создаётся из временного файла `mkstemp`
  с правами только для владельца; последующий `chmod` в `pipeline.py`
  сохранён, наблюдаемые права не ослаблены (#45).
- `rotate_key()` выполняет три записи в keyring в фиксированном порядке: carry предыдущего активного ключа в retired, запись нового активного ключа, verification чтением и prune истории (#46, ADR-46). Неподтверждённая смена активного ключа или незавершённый prune дают `KeystoreError` и код 4 без key material в сообщении; активный ключ не теряется, повторный `pgw key rotate` приводит keyring к bounded-состоянию. Состав CLI-команд, коды возврата, схема манифеста и версия пакета не изменены.

## [0.4.0] — 2026-08-19

### Ломающие изменения (коды завершения CLI)

- Ошибка разбора аргументов командной строки: 2 → 3 (#26, ADR-29).
- `pgw` без команды: 1 → 3; `pgw key` без подкоманды: 0 → 3 (#30, ADR-30).
- Ошибка записи результата `restore --out`, представленная
  `ConfigurationError`: 1 → 3 (#28, ADR-31).
- Отказ создания родительского каталога для `restore --out`: 1 → 3, prefix
  stderr `Ошибка записи` вместо `Непредвиденная ошибка` (#36, ADR-33).

Внешний вызывающий код, который различает коды завершения CLI, требует
пересмотра: код 2 закреплён только за PENDING, код 3 — за ошибками
конфигурации, целостности и записи.

### Changed

- **Изменено (поведение CLI):** ошибка разбора аргументов командной строки
  завершает процесс кодом 3 вместо 2; код 2 закреплён только за PENDING
  (#26, ADR-29). Текст usage/error в stderr, команды, флаги и остальные
  коды завершения не изменились; `--help` по-прежнему даёт код 0.
- Внутреннее: фасад получает `token_count` из `PipelineResult` и больше
  не перечитывает `route.json` после успешной подготовки (ADR-32, #32).
  Публичный `PreparedPayload.token_count`, формат `route.json` и
  `ROUTE_FORMAT_VERSION` 1.1 не изменились; CLI не затронут.
- CLI: верхнеуровневая команда и подкоманда `pgw key` стали обязательными.
  `pgw` без команды: 1 → 3, `pgw key` без подкоманды: 0 → 3. Явный `--help`
  остаётся кодом 0, PENDING остаётся кодом 2 (ADR-30, #30).
- CLI: ошибка записи результата `restore` в `--out`, представленная
  `ConfigurationError`, завершает процесс кодом 3 вместо 1 (ADR-31, #28).
  Текст stderr `Ошибка записи: ...` не изменился; `FileExistsError`
  остаётся кодом 3, неизвестная ошибка фазы записи — кодом 1.
- `restore --out`: отказ создания родительского каталога завершает CLI кодом 3
  вместо 1, prefix stderr — `Ошибка записи` вместо `Непредвиденная ошибка`
  (#36, ADR-33). Отсутствующие родительские каталоги по-прежнему создаются
  автоматически; алгоритм атомарной записи и текст `FileExistsError` не
  изменились.

### Removed

- Внутреннее: `PrivacyGateway._read_token_count` — повторное чтение и
  JSON-разбор `route.json` ради счётчика токенов (#32).
- CLI: ручная печать help с кодами 0 и 1 для отсутствующей команды и
  недостижимый `sys.exit(1)` после help-action.

## [0.3.0] — 2026-08-15

### Добавлено (#14 — библиотечный API)

- `facade.py` — публичный фасад `PrivacyGateway` с методами `prepare`, `restore`
  и `discard` поверх существующего конвейера, без дублирования детекции,
  токенизации, шифрования и manifest.
- Публичные модели `GatewayConfig`, `PreparedPayload`, `RestoredPayload` и
  непрозрачный `RestoreContext` с сериализацией через `to_token`/`from_token`.
- `exceptions.py` — стабильная иерархия: `PrivacyGatewayError`,
  `ConfigurationError`, `DetectionError`, `KeyStoreError`, `IntegrityError`,
  `RestoreError`, `StrictTokenError`.
- Стабильный публичный путь импорта через `privacy_gateway.__all__` и маркер
  `py.typed` в поставке пакета.
- `docs/LIBRARY_API.md` — контракт, жизненный цикл контекста,
  потокобезопасность, правила очистки и fail-closed.
- Тесты: `test_public_contract.py`, `test_facade_prepare.py`,
  `test_facade_restore.py` — 51 тест, включая round-trip, Unicode, несколько
  значений, недействительный контекст, повреждение артефактов, отсутствие
  ключа и строгий режим.
- ADR-26, ADR-27, ADR-28 в `docs/DECISIONS.md`.

### Не изменено (#14)

- `cli.py`, `pipeline.py`, `restore.py`, `manifest.py`, `keystore.py`,
  `routing.py` и `models.py` не затронуты: команды, параметры и коды
  завершения 0/1/2/3/4/5 сохранены.

### Добавлено (Э8 — ротация ключей и MultiFernet)

- `crypto.py` — расширен поддержкой MultiFernet:
  - `encrypt_multi(plaintext, keys)` — шифрует первым ключом списка (`keys[0]`);
  - `decrypt_multi(ciphertext, keys)` — перебирает ключи по очереди до первого успешного расшифрования;
  - при исчерпании всех ключей поднимает `DecryptionError`.

- `keystore.py` — расширен поддержкой ротации:
  - `rotate_key()` — создаёт новый active-ключ, сохраняет текущий как retired; сначала записывает retired, затем active (атомарность в смысле keystore);
  - `get_all_keys()` — возвращает `[active_key, retired_key]`; новый ключ первым гарантирует шифрование новых манифестов активным ключом;
  - `delete_key()` — удаляет active и retired ключи; операция необратима.

- Команда `pgw key` с тремя подкомандами:
  - `pgw key create` — создать новый активный ключ (ошибка, если ключ уже существует);
  - `pgw key rotate` — ротировать ключ (старый сохраняется как retired, новый становится active);
  - `pgw key delete` — удалить ключ с предупреждением о необратимости; требует `--yes` в интерактивном режиме.

- `restore_text` теперь использует `get_all_keys()` + `decrypt_multi`:
  - манифесты, созданные до последней ротации, читаются без ручных действий (ADR-23);
  - новые манифесты шифруются активным ключом.

- Разведён код возврата 5 для строгого токенного отказа:
  - `RestoreStrictError` — отдельный класс исключения (не наследник `RestoreError`);
  - CLI отлавливает `RestoreStrictError` явно и завершается с кодом 5;
  - ошибки конфигурации/целостности по-прежнему возвращают код 3.

- `tests/test_key_rotation.py` — тесты ротации и жизненного цикла ключей:
  - после `rotate_key()` активный ключ новый; старый не расшифрует новый шифртекст;
  - манифест, созданный до ротации, читается через `get_all_keys()` + `decrypt_multi` (ADR-23);
  - нарушение порядка ключей в MultiFernet обнаруживается при шифровании;
  - прерывание `rotate_key` до завершения второй записи оставляет active без изменений;
  - удаление ключа делает данные нечитаемыми (`KeyNotFoundError`, `DecryptionError`);
  - полный цикл `create → prepare → restore → rotate → restore` старого манифеста;
  - коды 3, 4, 5 различимы между собой.

### Добавлено (Э7 — восстановление текста)

- `restore.py` — сквозное восстановление исходных значений в ответе LLM:
  - загрузка и проверка `route.json`;
  - выбор `manifest_path` с поддержкой явного `--manifest`;
  - разрешение относительного пути от каталога `route.json`;
  - проверка целостности до обращения к keyring и расшифровки;
  - загрузка и расшифровка `manifest.json`;
  - подстановка всех известных токенов;
  - формирование отчёта без исходных и восстановленных значений.

- Команда `pgw restore`:
  - ответ LLM читается из файла или stdin;
  - `--route` задаёт обязательный путь к `route.json`;
  - `--manifest` переопределяет путь к манифесту;
  - `--out` записывает восстановленный текст в файл;
  - `--overwrite` разрешает замену существующего результата;
  - `--lenient` явно включает мягкий режим;
  - без `--out` восстановленный текст выводится в stdout;
  - служебный отчёт без plaintext выводится отдельно.

- Классификация токенов в недоверенном ответе LLM:
  - известные токены восстанавливаются;
  - неизвестные токены вызывают отказ в строгом режиме;
  - искажённые кандидаты вызывают отказ в строгом режиме;
  - пропавшие токены включаются в отчёт без произвольной подстановки;
  - дублированные известные токены заменяются во всех вхождениях;
  - регистр токенов не нормализуется автоматически.

- Строгий режим включён по умолчанию. Мягкий режим доступен только через
  явный флаг `--lenient`.

- Атомарная запись восстановленного результата через временный файл в
  каталоге назначения и `os.replace`.

- Добавлены модели результата восстановления и безопасного отчёта без
  расшифрованных значений.

- Добавлены тесты Э7:
  - точный и Unicode round-trip `prepare → restore`;
  - чтение ответа LLM из stdin;
  - строгий отказ для неизвестных и искажённых токенов;
  - мягкий режим только по явному флагу;
  - отчёт о пропавших и дублированных токенах;
  - поддержка `route.json` версий `1.0` и `1.1`;
  - отказ для неизвестной версии;
  - проверка целостности до keyring и расшифровки;
  - обнаружение подменённого или повреждённого манифеста;
  - разрешение относительного `manifest_path`;
  - читаемые ошибки чужого или отсутствующего ключа;
  - отсутствие plaintext в служебном отчёте;
  - отсутствие выходного файла при ошибке;
  - защита существующего результата без `--overwrite`.

### Добавлено (целостность артефактов)

- `route.json` версии `1.1` связывается с финальным `manifest.json` через
  поле `manifest_sha256`, содержащее SHA-256 всех байтов файла.
- Добавлена публичная функция
  `verify_manifest_integrity(route_data: dict, manifest_path: Path) -> None`.
- Версия `route.json` `"1.0"` поддерживается без контрольной суммы для
  обратной совместимости.
- Версия `"1.1"` требует корректного `manifest_sha256`.
- Неизвестные версии, отсутствующий файл и несовпадение суммы отклоняются
  через `ConfigurationError`.

### Изменено

- Контрольная сумма вычисляется после атомарной записи `manifest.json` на
  финальный путь; затем атомарно записывается связанный `route.json`.
- `verify_manifest_integrity` вызывается для фактически выбранного
  манифеста до keyring, загрузки и расшифровки.
- Код возврата 3 также используется для ошибки целостности и строгого
  отказа `restore`; ошибка keyring по-прежнему возвращает код 4.
- Документация обновлена для Э7:
  - `README.md` описывает команду и цикл `prepare → restore`;
  - `docs/ARCHITECTURE.md` описывает поток восстановления;
  - `docs/SECURITY.md` рассматривает ответ LLM как недоверенный вход;
  - `docs/DECISIONS.md` фиксирует архитектурные решения Э7.
- Уточнено, что SHA-256 обнаруживает рассинхронизацию и повреждение, но без
  подписи не обеспечивает аутентичность и не защищает от согласованной
  подмены обоих файлов.

### Изменено (Э8)

- `restore_text` использует `get_all_keys()` + `decrypt_multi` вместо
  одиночного `get_key()` — обратная совместимость манифестов после ротации (ADR-23).
- Код возврата 5 выделен для строгого токенного отказа (`RestoreStrictError`);
  код 3 остаётся для ошибок конфигурации и целостности (ADR-21).
- `docs/DECISIONS.md` обновлён: добавлены ADR-21…ADR-25; ADR-06 переведён
  в статус «действует» (MultiFernet реализован).

## [0.2.0] — Этап Э6

### Добавлено (Э6 — YAML-маршрутизация и конвейер prepare)

- `routing.py` — загрузка и валидация YAML-конфига маршрутизации:
  - `load_routing_config(path: Path | None) -> RoutingConfig`
  - Загрузка только через `yaml.safe_load` (защита от deserialization-атак)
  - Явная ошибка при неизвестных ключах верхнего уровня и в секции `rules`
  - Явная ошибка при конфликте `tokenize` / `block_unconditionally`
  - Безопасные умолчания при отсутствии файла (не ошибка)

- `pipeline.py` — сквозной конвейер подготовки текста:
  - `prepare_pipeline(text, source_ref, routing_cfg, key, out_dir, overwrite) -> PipelineResult`
  - Порядок: детектор → фильтрация по RoutingConfig → токенизатор → манифест → валидатор → запись артефактов
  - Атомарная запись `prompt.txt` и `route.json` через временный файл + `rename`
  - Артефакты создаются **только** при статусе OK
  - `route.json` содержит `format_version: "1.0"` для Э7
  - `manifest.json` создаётся с правами `rw-------`
  - `PipelineResult` — публичный контракт результата конвейера

- `cli.py` — полная реализация команды `pgw prepare`:
  - Флаги: `--out`, `--routing`, `--config`, `--encoding`, `--overwrite`
  - Коды завершения: 0=OK, 2=PENDING, 3=BLOCKED/config, 4=keystore, 1=unexpected

- `tests/test_routing.py` — тесты YAML-маршрутизации:
  - Защита от YAML-инъекции (`!!python/object/apply`)
  - Неизвестные ключи верхнего уровня и в rules
  - Конфликт tokenize/block_unconditionally
  - Битый YAML, отсутствующий файл, None-путь
  - Валидный конфиг, невалидный тип сущности

- `tests/test_cli_prepare.py` — сквозные тесты команды prepare:
  - Создание артефактов при OK
  - `prompt.txt` не содержит исходных значений
  - `route.json` не содержит чувствительных данных, содержит `format_version`
  - `manifest.json` создан и зашифрован
  - Режим stdin (`source_ref="stdin"`)
  - BLOCKED: ненулевой код, файлы не созданы, сообщение без утечки значений
  - PENDING: код отличается от BLOCKED
  - Пустой ввод, защита от перезаписи без `--overwrite`
  - Понятное сообщение при `KeyNotFoundError`

### Обновлено (Э6)
- `docs/ARCHITECTURE.md` — добавлены `routing.py`, `pipeline.py`, форматы артефактов, атомарность записи
- `docs/DECISIONS.md` — добавлены ADR-10 (safe_load), ADR-11 (fail closed конфиг), ADR-12 (атомарность), ADR-13 (format_version)
- `docs/SECURITY.md` — добавлены разделы по безопасности YAML-конфига и содержимому route.json
- `README.md` — статус Э6 обновлён, добавлен раздел по команде prepare

## [0.1.0] — Этапы Э1–Э5

### Добавлено (Э1 — каркас)
- Структура проекта: `src/privacy_gateway/`, `tests/`, `docs/`, `config.example/`
- `pyproject.toml` с зависимостями (`cryptography`, `keyring`, `PyYAML`) и dev-зависимостями
- CI: GitHub Actions — тесты на `ubuntu-latest` + `windows-latest`
- CI: отдельный workflow `pre-commit` со сканированием секретов (`detect-secrets` v1.5.0)
- `.secrets.baseline` с 2 известными записями (`is_secret: false`) в `tests/test_detector.py`
- `SECURITY.md` — политика безопасности репозитория
- Примеры конфигурации в `config.example/entities.yaml`
- `cli.py` — точка входа `pgw`, заглушки команд `prepare` и `restore`

### Добавлено (Э2 — чтение входа)
- `models.py` — все типизированные модели данных: `EntityType`, `DetectionConfidence`,
  `InputSource`, `ProcessingStatus`, `InputText`, `DetectedEntity`, `TokenRecord`,
  `ManifestEntry`; исключения `InputError`, `UnsupportedInputError`, `EncodingError`,
  `ConfigurationError`
- `input_parser.py` — безопасное чтение файла или stdin, явная кодировка
- `cli.py` — команда `pgw detect` c флагами `--encoding` и `--config`
- Кроссплатформенное чтение путей: UNC, `C:\...`, POSIX `/opt/...`

### Добавлено (Э3 — детектор)
- `detector.py` — regex-паттерны: EMAIL, PHONE, HOST (IPv4), ENDPOINT (URL),
  RESOURCE (пути), DATE, AMOUNT, секреты (PASSWORD, API_TOKEN, PRIVATE_KEY,
  CONNECTION_STRING)
- Словарный детектор (PERSON, ORG, SYSTEM, PROJECT, DEPARTMENT, ROLE, ENVIRONMENT)
- Таблица приоритетов перекрытий (`_TYPE_PRIORITY`, `_SECRET_KIND_PRIORITY`)
- `DetectorConfig` и `load_config()` для загрузки конфигурации из YAML
- Детерминированное разрешение перекрытий (`_resolve_overlaps`)

### Добавлено (Э4 — токенизация и шифрование)
- `crypto.py` — `encrypt`, `decrypt`, `generate_key`, `DecryptionError`; Fernet
- `keystore.py` — `get_key`, `create_key`, `delete_key`, `KeystoreError`,
  `KeyNotFoundError`; валидация backend по allowlist; поддержка `PGW_KEYRING_BACKEND`
- `tokenizer.py` — `tokenize`, `PerDocumentStrategy`, `TokenAssignmentStrategy`
  (Protocol); вариант A (per-document счётчик)
- `manifest.py` — `build_manifest`, `save_manifest`, `load_manifest`,
  `decrypt_manifest_entry`; JSON-формат, `encrypted_value` в hex
- Исправлен дефект приёмки Э4 (коммит `2704d6d`)

### Добавлено (Э5 — валидатор)
- `validator.py` — `validate`, `ValidationResult`, `ValidationFinding`
- Негативные проверки: email, IPv4, IPv6, телефоны, secret_keyword, PEM,
  высокоэнтропийные строки (порог Шеннона 3.0, минимальная длина 16 символов)
- Позитивные проверки: формат `[TYPE_N]`, вложенные/незакрытые скобки,
  неизвестный тип токена
- Семантика `PENDING` задокументирована в `models.py` и `validator.py`
- `ProcessingStatus` в `models.py` расширен docstring'ом с полной семантикой

[Unreleased]: https://github.com/MRDK80/allonym/compare/v0.5.0...HEAD
[0.5.0]: https://github.com/MRDK80/privacy-gateway/compare/v0.4.0...v0.5.0
[0.4.0]: https://github.com/MRDK80/privacy-gateway/compare/v0.3.0...v0.4.0
[0.3.0]: https://github.com/MRDK80/privacy-gateway/commits/main
[0.2.0]: https://github.com/MRDK80/privacy-gateway/commits/main
[0.1.0]: https://github.com/MRDK80/privacy-gateway/commits/main
