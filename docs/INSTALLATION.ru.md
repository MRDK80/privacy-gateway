# Установка CLI и Library API

[English](INSTALLATION.md) | [Русский](INSTALLATION.ru.md)

Translation of: INSTALLATION.md  
Reviewed against commit: 5db3e6702e979ba39c2897026b7872e86e2fb704
Translation status: current

Поддерживаются Python 3.11 и 3.12 на Linux и Windows. Проверьте версию
выбранного интерпретатора; `requires-python >=3.11` не расширяет tested matrix.
Команды ниже устанавливают конкретный исходный commit, а не editable checkout.
Git должен быть доступен установщику. Наличие нашего релиза на PyPI пока не
подтверждено: не заменяйте source URL случайным одноимённым пакетом из index.
После отдельно подтверждённой публикации installation spec можно заменить
проверенным `allonym==VERSION` из release evidence.

Для CLI выберите pipx: его отдельное окружение не делает Library API доступным
вашему Python-проекту. Для Library API используйте отдельный venv с pip.
Установка требует чтения GitHub и package index; не отключайте TLS и не
используйте sudo. Диагностика doctor не отправляет внешних сетевых запросов.
Установка пакета не создаёт ключ в системном keyring и профиль подписи.
Настройте их явно в доверенной локальной учётной записи по
[инструкции первого запуска](../README.ru.md#первый-запуск) до подготовки данных.

<!-- pgw-section: cli-install -->
## CLI через pipx

Bootstrap venv содержит только установщик pipx; приложение устанавливается в
собственное pipx-окружение. Глобальный Python и shell profile не меняются.
В примерах путь к `allonym` вычисляется через pipx, поэтому перезапуск shell и
`ensurepath` не требуются. Если pipx уже установлен, можно использовать его
вместо bootstrap venv. См. [официальную инструкцию pipx](https://pipx.pypa.io/stable/how-to/install-pipx.html).

### Linux (bash)

Откройте пустую рабочую папку. `ALLONYM_PYTHON` позволяет выбрать установленный
Python 3.11 вместо используемого по умолчанию 3.12.

<!-- pgw-install-smoke: cli-linux -->
```bash
set -e
Python="${ALLONYM_PYTHON:-python3.12}"
Source="git+https://github.com/MRDK80/privacy-gateway.git@55fa6354b7e263e3ce89607e06e7a44c04cdc2bd"
"$Python" -m venv .pipx-tools
PipxPython="$PWD/.pipx-tools/bin/python"
"$PipxPython" -m pip install pipx
"$PipxPython" -m pipx install --python "$Python" "$Source"
PipxBin="$("$PipxPython" -m pipx environment --value PIPX_BIN_DIR)"
Allonym="$PipxBin/allonym"
Pgw="$PipxBin/pgw"
"$PipxPython" -m pipx list --short
"$Allonym" --help
"$Allonym" --describe
"$Pgw" --describe
"$Allonym" doctor
```

### Windows PowerShell

Выберите установленный Python 3.11/3.12 командой `python --version` или задайте
`$env:ALLONYM_PYTHON` его путём. Активация и изменение ExecutionPolicy не нужны.

<!-- pgw-install-smoke: cli-windows -->
```powershell
$ErrorActionPreference = 'Stop'
$Python = if ($env:ALLONYM_PYTHON) { $env:ALLONYM_PYTHON } else { 'python' }
$Source = 'git+https://github.com/MRDK80/privacy-gateway.git@55fa6354b7e263e3ce89607e06e7a44c04cdc2bd'
& $Python -m venv .pipx-tools
if ($LASTEXITCODE -ne 0) { throw 'venv failed' }
$PipxPython = Join-Path $PWD '.pipx-tools\Scripts\python.exe'
& $PipxPython -m pip install pipx
if ($LASTEXITCODE -ne 0) { throw 'pipx bootstrap failed' }
& $PipxPython -m pipx install --python $Python $Source
if ($LASTEXITCODE -ne 0) { throw 'pipx install failed' }
$PipxBin = & $PipxPython -m pipx environment --value PIPX_BIN_DIR
if ($LASTEXITCODE -ne 0) { throw 'pipx path failed' }
$Allonym = Join-Path $PipxBin 'allonym.exe'
$Pgw = Join-Path $PipxBin 'pgw.exe'
& $PipxPython -m pipx list --short
if ($LASTEXITCODE -ne 0) { throw 'pipx list failed' }
& $Allonym --help
if ($LASTEXITCODE -ne 0) { throw 'help failed' }
& $Allonym --describe
if ($LASTEXITCODE -ne 0) { throw 'describe failed' }
& $Pgw --describe
if ($LASTEXITCODE -ne 0) { throw 'compatibility describe failed' }
& $Allonym doctor
if ($LASTEXITCODE -ne 0) { throw 'doctor failed' }
```

<!-- pgw-section: library-install -->
## Library API через venv и pip

Откройте отдельную пустую папку для проекта. Версия печатается через
metadata: ни у `allonym`, ни у `pgw` нет отдельного флага `--version`.

### Linux (bash)

<!-- pgw-install-smoke: library-linux -->
```bash
set -e
Python="${ALLONYM_PYTHON:-python3.12}"
Source="git+https://github.com/MRDK80/privacy-gateway.git@55fa6354b7e263e3ce89607e06e7a44c04cdc2bd"
"$Python" -m venv .venv
VenvPython="$PWD/.venv/bin/python"
"$VenvPython" -m pip install "$Source"
"$VenvPython" -c 'from importlib.metadata import version; from allonym import PrivacyGateway; print(version("allonym"))'
"$VenvPython" -m allonym --help
"$VenvPython" -m allonym --describe
"$VenvPython" -B -m allonym doctor
```

### Windows PowerShell

<!-- pgw-install-smoke: library-windows -->
```powershell
$ErrorActionPreference = 'Stop'
$Python = if ($env:ALLONYM_PYTHON) { $env:ALLONYM_PYTHON } else { 'python' }
$Source = 'git+https://github.com/MRDK80/privacy-gateway.git@55fa6354b7e263e3ce89607e06e7a44c04cdc2bd'
& $Python -m venv .venv
if ($LASTEXITCODE -ne 0) { throw 'venv failed' }
$VenvPython = Join-Path $PWD '.venv\Scripts\python.exe'
& $VenvPython -m pip install $Source
if ($LASTEXITCODE -ne 0) { throw 'pip install failed' }
& $VenvPython -c 'from importlib.metadata import version; from allonym import PrivacyGateway; print(version("allonym"))'
if ($LASTEXITCODE -ne 0) { throw 'import failed' }
& $VenvPython -m allonym --help
if ($LASTEXITCODE -ne 0) { throw 'help failed' }
& $VenvPython -m allonym --describe
if ($LASTEXITCODE -ne 0) { throw 'describe failed' }
& $VenvPython -B -m allonym doctor
if ($LASTEXITCODE -ne 0) { throw 'doctor failed' }
```

<!-- pgw-section: maintenance -->
## Обновление и удаление

Команды ниже используют переменные соответствующего примера установки.
При переустановке pipx использует записанный источник. Чтобы сменить источник
CLI, удалите CLI и повторите исходную установку, указав в `Source` новый
проверенный SHA или подтверждённую версию релиза. Для обновления библиотеки
задайте проверенный источник в `Source` перед командой обновления. Удаление
затрагивает пакет. Ключи, конфигурация и пользовательские файлы сохраняются.
При смене установленного пакета сохраняйте управляемый владельцем профиль
подписи, ключ в keyring и локальные пары артефактов. Запишите проверенный SHA
источника, затем проверьте `--describe` и синтетическое восстановление с тем
же профилем и ключом после смены. Переустановка пакета не переносит архивы
и не создаёт резервную копию ключа; не используйте `allonym key create --force`
как шаг обновления. Локальная проверка и restore показаны в
[CLI-сценарии](../examples/06_cli_round_trip.ru.md).

### pipx, Linux

<!-- pgw-install-smoke: maintain-cli-linux -->
```bash
set -e
"$PipxPython" -m pipx reinstall allonym
"$Allonym" --describe
"$Pgw" --describe
"$PipxPython" -m pipx uninstall allonym
```

### pipx, Windows PowerShell

<!-- pgw-install-smoke: maintain-cli-windows -->
```powershell
& $PipxPython -m pipx reinstall allonym
if ($LASTEXITCODE -ne 0) { throw 'pipx reinstall failed' }
& $Allonym --describe
if ($LASTEXITCODE -ne 0) { throw 'describe after reinstall failed' }
& $Pgw --describe
if ($LASTEXITCODE -ne 0) { throw 'compatibility describe after reinstall failed' }
& $PipxPython -m pipx uninstall allonym
if ($LASTEXITCODE -ne 0) { throw 'pipx uninstall failed' }
```

### Library, Linux

<!-- pgw-install-smoke: maintain-library-linux -->
```bash
set -e
"$VenvPython" -m pip install --upgrade "$Source"
"$VenvPython" -m pip uninstall --yes allonym
```

### Library, Windows PowerShell

<!-- pgw-install-smoke: maintain-library-windows -->
```powershell
& $VenvPython -m pip install --upgrade $Source
if ($LASTEXITCODE -ne 0) { throw 'pip upgrade failed' }
& $VenvPython -m pip uninstall --yes allonym
if ($LASTEXITCODE -ne 0) { throw 'pip uninstall failed' }
```

<!-- pgw-section: troubleshooting -->
## Проверка и troubleshooting

- `allonym --describe` — актуальные команды/параметры; `pgw` остаётся
  совместимым алиасом. Каталог здесь не копируется.
- Doctor печатает закрытый отчёт из [ADR-113](ADR-113-safe-doctor.md). WARNING
  keyring не доказывает ошибку установки: predicate не обещает unlock или
  наличие ключа. Используйте безопасный системный backend по [security guide](SECURITY.md),
  без обхода allowlist. Не прикладывайте конфигурацию, credentials и окружение.
- Read-only относится к диагностическим проверкам, конфигурации и keyring;
  стандартный import-cache CPython может записываться при обычном запуске.
  Для исключения этих записей используйте `-B` перед `-m`, как в venv-примере.
- Если `allonym` не найден, используйте вычисленный путь `Allonym`, а не случайный
  одноимённый executable из другого Python. Для library запускайте именно
  `VenvPython`; pipx не добавляет API в окружение вашего приложения.
- Unsupported Python: установите 3.11/3.12 и создайте новое окружение, не
  меняя системные пакеты. Причина missing-dependency FAILURE выясняется по
  состоянию выбранного окружения; не отключайте TLS или security controls.
- Единственный extra — `dev`, только для разработки по CONTRIBUTING.
  NER/proxy/provider extras отсутствуют: см. [DEPENDENCIES](DEPENDENCIES.md).

После установки — [синтетический quickstart](../examples/01_quickstart.py)
и [examples epic #96](https://github.com/MRDK80/privacy-gateway/issues/96).
Для полного примера checkout examples нужен отдельно: wheel не обещает
установку repository examples. Ключи создаются только вашим явным действием.

<!-- pgw-section: evidence -->
## Evidence

Source SHA выше фиксирует слитый кандидат пакета Allonym из #569. Installation smoke извлекает
эти именованные блоки и исполняет native bash/PowerShell в новых изолированных
каталогах. Installer network разрешена; doctor использует принятую ограниченную
read-only capability-проверку. Отдельный artifact smoke #112 проверяет wheel/sdist
текущего кандидата: source-install smoke их не заменяет. Фактические SHA/jobs и
результаты фиксируются в PR и post-merge CI отдельно, успех не предполагается
до первичного результата.

Smoke ожидает каждый native блок не более 600 секунд, без автоматических
повторов. Cleanup process group/tree выполняется best-effort; это не hard
watchdog или атомарная гарантия PID identity. При timeout сценарий не считается
успешным; `cleanup-status.txt` сохраняет результат. На Windows исход очистки
дерева остаётся непроверенным, особенно если shell уже завершился: требуется
разобрать этот отказ до нового прогона, а не считать его успешным cleanup.

Получение пакетов не заявляется полностью offline. После установки зависимостей
отдельные синтетические tests quickstart/scenarios запрещают сеть и реальный
keyring, используют временные home/workspace и ключ в памяти. Они не доказывают
готовность реального vault. См. tests в [индексе примеров](../examples/README.md).
