# 06_cli_round_trip.md

[English](06_cli_round_trip.md) | [Русский](06_cli_round_trip.ru.md)

Translation of: 06_cli_round_trip.md  
Reviewed against commit: babdff181630867101e4e7e6707f64c8587fb1c2
Translation status: current

Сквозной сценарий CLI: подготовка запроса, локальная имитация внешнего
ответа, восстановление значений и очистка артефактов. Пример показывает
только фактически существующие команды и флаги `allonym`.

Пример без исполняемого скрипта: сценарий состоит из вызовов CLI, а
`allonym key create` изменяет системный keyring текущей учётной записи.
Автоматическая проверка сценария выполняется в
`tests/test_examples_cli_round_trip.py` на изолированном keystore.

Для команд ниже один раз создайте профиль `./signing-profile` по [инструкции](../README.ru.md).

<!-- pgw-section: provider-boundary -->
## Требования безопасности

- Внешний провайдер в примере не вызывается: ответ имитируется локальным
  детерминированным преобразованием защищённого текста.
- За границу доверия передаётся только `prompt.txt`.
- `route.json` и `manifest.json` остаются локально и никуда не отправляются.
- Ключевой материал не печатается ни одной командой.
- Все рабочие файлы создаются в отдельном каталоге и удаляются на шаге
  очистки.

## Подготовка окружения

Начните с чистой установки CLI по [инструкции](../docs/INSTALLATION.ru.md)
и отдельного checkout с этим примером. Используйте вычисленный там путь к
установленному executable (`Allonym` в Bash или PowerShell); ниже он обозначен
как `allonym`. Если его нет в `PATH`, замените `allonym` ниже на `"$Allonym"` в Bash
или на `& $Allonym` в PowerShell. Окружение venv для библиотеки из инструкции существует отдельно.
Ручные команды с ключом ниже обращаются к системному keyring; автоматический
тест вместо него использует изолированное хранилище.

```bash
allonym key status
```

Если активного ключа нет, `allonym key status` завершается кодом `3` и печатает
в stderr `Key not found. Run 'allonym key create'.`. Создание ключа:

```bash
allonym key create
```

Успех даёт код `0` и stdout `Key created successfully.`. Повторный
`allonym key create` без `--force` завершается кодом `3`: существующий ключ
не перезаписывается молча.

## Шаг 1. Синтетический запрос

Bash:

```bash
mkdir -p ./pgw_demo
cat > ./pgw_demo/request.txt <<'EOF'
Клиент user@example.com сообщил сбой на узле 192.0.2.10.
Контактный телефон +7 900 000-00-00.
EOF
```

PowerShell:

```powershell
New-Item -ItemType Directory -Force -Path .\pgw_demo | Out-Null
@'
Клиент user@example.com сообщил сбой на узле 192.0.2.10.
Контактный телефон +7 900 000-00-00.
'@ | Set-Content -Encoding utf8 .\pgw_demo\request.txt
```

Значения синтетические: домен `example.com`, адрес из документационного
диапазона `192.0.2.0/24` и явно тестовый телефон. Это не утверждение о резервировании любых
телефонных номеров.

## Шаг 2. Подготовка запроса

```bash
allonym prepare --signing-profile ./signing-profile ./pgw_demo/request.txt --out ./pgw_demo/work
```

Код `0`, stdout одной строкой:

```text
OK: <prompt.txt> / <route.json> / <manifest.json>
```

В каталоге `./pgw_demo/work` появляются четыре файла: `prompt.txt`,
`route.json`, `manifest.json` и отделённая подпись `route.json.sig`. Подкаталоги не создаются. Поддерживаемые
исходные значения этого примера отсутствуют в prompt и route; значения хранятся
только в зашифрованных полях `manifest.json`. Другие чувствительные или
идентифицирующие данные детектор может пропустить: результат нельзя отправлять
без проверки.

Повторный `allonym prepare` в тот же каталог без `--overwrite` завершается
кодом `3` и печатает в stderr строку с префиксом `BLOCKED:`; существующие
артефакты не перезаписываются.

Если prepare вернул `PENDING` (код 2) или `BLOCKED` (код 3), ничего не
отправляйте: пригодный комплект артефактов не создаётся. `PENDING` требует
локального решения человека; флага одобрения в CLI нет. Прочитайте причину,
напечатанную prepare, и локально изучите вход. `allonym detect` даёт отдельные
ограниченные метаданные, но не повторяет находки валидатора. Остановитесь
либо исправьте исходный текст или политику штатным доверенным способом и
повторите prepare
в новый каталог. Одобрение не разрешает экспорт незащищённого входа.

Перед любой передачей откройте `./pgw_demo/work/prompt.txt` локально в
доверенном редакторе. В этом синтетическом примере проверьте, что адрес
электронной почты, документационный IP-адрес и тестовый телефон заменены
токенами. Проверьте остальные слова и сочетания полей: они тоже могут
раскрывать чувствительный контекст. Если что-то осталось или вы не уверены,
не отправляйте файл; исправьте вход и подготовьте новый комплект артефактов.
`allonym detect` даёт диагностическую сводку, но не заменяет просмотр.
Никогда не отправляйте `route.json`, `route.json.sig`, `manifest.json`, профиль
подписи или восстановленный результат.

## Шаг 3. Имитация внешнего ответа

За границу доверия уходит только `prompt.txt`. Вместо внешнего провайдера
применяется детерминированное преобразование: к защищённому тексту
добавляется строка статуса, токены не изменяются.

Bash:

```bash
cp ./pgw_demo/work/prompt.txt ./pgw_demo/reply.txt
printf '\nСтатус: заявка принята.\n' >> ./pgw_demo/reply.txt
```

PowerShell:

```powershell
Copy-Item .\pgw_demo\work\prompt.txt .\pgw_demo\reply.txt
Add-Content -Encoding utf8 .\pgw_demo\reply.txt "`nСтатус: заявка принята."
```

## Шаг 4. Восстановление

```bash
allonym restore --signing-profile ./signing-profile ./pgw_demo/reply.txt \
  --route ./pgw_demo/work/route.json \
  --out ./pgw_demo/restored.txt
```

Код `0`. В stdout печатается `OK: <путь к restored.txt>`. Отчёт по токенам
идёт в stderr и начинается со строки вида `Restored: N/N tokens`.
Отчёт содержит только имена токенов и счётчики; исходные значения в него
не попадают.

Файл `./pgw_demo/restored.txt` содержит исходные значения и добавленную
строку статуса. Без `--out` восстановленный текст печатается в stdout без
добавления перевода строки.

Путь к `manifest.json` по умолчанию разрешается относительно каталога
`route.json`. Явный путь задаётся флагом `--manifest`.

<!-- pgw-section: strict-mode -->
## Шаг 5. Fail-closed сценарий

Строгий режим включён по умолчанию. Ответ с токеном, которого нет в
манифесте, отклоняется целиком.

Bash:

```bash
cp ./pgw_demo/work/prompt.txt ./pgw_demo/bad_reply.txt
printf '\nСвяжитесь с [EMAIL_99].\n' >> ./pgw_demo/bad_reply.txt
allonym restore --signing-profile ./signing-profile ./pgw_demo/bad_reply.txt \
  --route ./pgw_demo/work/route.json \
  --out ./pgw_demo/bad_restored.txt
```

Код `5`. В stderr печатается сообщение с префиксом
`Strict token rejection:`. Файл `./pgw_demo/bad_restored.txt` не
создаётся: частичный результат не публикуется. Исходные значения в stderr
не раскрываются.

Флаг `--lenient` переводит неизвестные и искажённые токены в
предупреждения и возвращает код `0`. Использовать его следует осознанно:
строгий режим — единственный, который гарантирует отказ вместо
частичного восстановления.

## Необязательно: перенос локального каталога артефактов

После шага 5 и до очистки перенесите **весь** каталог `work`, включая
`route.json.sig` и `manifest.json`, в пределах той же доверенной локальной
учётной записи. Запустите restore из другого рабочего каталога с тем же
профилем подписи и системным ключом. Относительный путь к манифесту разрешается
от каталога route, а не от текущего рабочего каталога. Это локальное
перемещение, не поддерживаемый экспорт ключа или доверия подписи на другую
машину; никакой из этих файлов не передаётся провайдеру.

Bash:

```bash
mv ./pgw_demo/work ./pgw_demo/moved-work
(
  cd ./pgw_demo
  allonym restore --signing-profile ../signing-profile reply.txt \
    --route moved-work/route.json --out restored_after_move.txt
)
```

PowerShell:

```powershell
Move-Item .\pgw_demo\work .\pgw_demo\moved-work
Push-Location .\pgw_demo
try {
    allonym restore --signing-profile ..\signing-profile .\reply.txt `
      --route .\moved-work\route.json --out .\restored_after_move.txt
    if ($LASTEXITCODE -ne 0) { throw 'restore after move failed' }
} finally {
    Pop-Location
}
```

Второй результат должен совпасть с `restored.txt` посимвольно и остаётся
чувствительным. Если профиль подписи или ключ недоступен, restore откажет:
одного скопированного каталога артефактов недостаточно.

<!-- pgw-section: cleanup -->
## Шаг 6. Очистка

Bash:

```bash
rm -rf ./pgw_demo
```

PowerShell:

```powershell
Remove-Item -Recurse -Force .\pgw_demo
```

Удаляется весь рабочий каталог, включая `manifest.json`. Ключ в keyring
командой очистки не затрагивается: CLI-команды удаления ключа не
существует. Управление ключом ограничено `allonym key create`,
`allonym key status` и `allonym key rotate`.

## Exit/result contract

| Шаг | Команда | Код | Наблюдаемый результат |
| --- | --- | --- | --- |
| Проверка ключа | `allonym key status` | `0` | stdout: ключ присутствует |
| Проверка ключа | `allonym key status` | `3` | stderr: ключ не найден |
| Создание ключа | `allonym key create` | `0` | stdout: ключ создан |
| Создание ключа | `allonym key create` повторно | `3` | stderr: ключ уже существует |
| Подготовка | `allonym prepare` | `0` | stdout: `OK: ... / ... / ...`, четыре артефакта |
| Подготовка с решением PENDING | `allonym prepare` | `2` | stderr: `PENDING:`, пригодных артефактов нет; локальная проверка и остановка либо повтор после исправления |
| Подготовка | `allonym prepare` без `--overwrite` | `3` | stderr: префикс `BLOCKED:` |
| Восстановление | `allonym restore --out` | `0` | stdout: `OK: <путь>`, отчёт в stderr |
| Восстановление | неизвестный токен, строгий режим | `5` | stderr: строгий отказ, файла нет |
| Любая команда | ключ недоступен | `4` | stderr: ошибка keystore |

Ошибка использования argparse даёт код `3`, а не `2`: код `2`
зарезервирован для статуса `PENDING`.

## Проверяемые инварианты

- `prompt.txt` и `route.json` не содержат исходных значений.
- Отчёт восстановления не содержит исходных значений.
- Round-trip точен: восстановленный текст содержит исходные значения
  запроса.
- При строгом отказе файл результата не создаётся.
- Рабочий каталог полностью удаляется на шаге очистки.
- Сценарий не обращается к сети.

Автоматическая проверка: `tests/test_examples_cli_round_trip.py`. Тест
запускает те же команды отдельными процессами на Linux и Windows,
подменяя keystore в изолированном `PYTHONPATH`, поэтому системный keyring
и домашний каталог пользователя не используются.


Перед необязательным JSON-сценарием ниже сохраните нужный ответ в
`response.txt`: предыдущий основной сценарий использовал `reply.txt`.
Пример с перенаправлением каталога в файл выполняйте до шага очистки
`pgw_demo` либо заново создайте этот каталог; сам `allonym --describe` файлов
не создаёт, файл создаёт shell redirect.

<!-- pgw-section: json-mode -->
## Автоматизация через JSON

```bash
allonym --json prepare --signing-profile ./signing-profile ./pgw_demo/request.txt --out ./pgw_demo/work
allonym --json key status
allonym --json restore --signing-profile ./signing-profile ./pgw_demo/response.txt \
  --route ./pgw_demo/work/route.json \
  --out ./pgw_demo/restored.txt
```

`restore --json` требует `--out`: восстановленный чувствительный текст попадает
только в указанный файл, а stdout содержит один служебный JSON object. Передавать
`route.json`, `manifest.json` или восстановленный файл провайдеру нельзя.
Контракт описан в
[`docs/ADR-150-cli-json-contract.md`](../docs/ADR-150-cli-json-contract.md).
<!-- pgw-section: catalog -->
## Машиночитаемый каталог для агента

До первого операционного вызова агент может получить фактический CLI-контракт
без парсинга help:

```bash
allonym --describe
```

Вывод — один JSON object: команды, параметры с признаком обязательности,
машинные типы, допустимые значения, форматы вывода, side effects, process exit
codes и machine error codes.

Безопасный сценарий использования — выбрать команды, поддерживающие
JSON-режим, до запуска операционного вызова:

```bash
allonym --describe > ./pgw_demo/catalog.json
python - <<'PY'
import json

with open("./pgw_demo/catalog.json", encoding="utf-8") as handle:
    catalog = json.load(handle)

print(catalog["schema_version"], catalog["kind"])
for command in catalog["commands"]:
    if "json" in command["output_formats"]:
        print(command["id"], command["json_mode_requires"])
PY
```

`allonym --describe` не читает `request.txt`, `route.json` и `manifest.json`, не
обращается к keyring и не создаёт файлов, поэтому его можно выполнять до
`allonym key create`. Каталог не содержит ключевого материала, исходных значений,
локальных абсолютных путей и значений окружения. Повторный вызов на той же
версии кода даёт побайтово одинаковый результат.

Каталог отражает фактическое состояние: `detect` работает только в
человекочитаемом режиме, а `restore` в JSON-режиме требует `--out`. Контракт
каталога описан в
[`docs/ADR-151-cli-introspection.md`](../docs/ADR-151-cli-introspection.md).
