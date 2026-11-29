# puml_to_sequencediagram.py

Конвертер PlantUML sequence-диаграмм в sequencediagram.org или Mermaid.

## Запуск

```powershell
python platform/scripts/puml_to_sequencediagram.py <input.puml> [<input2.puml> ...] [ключи]
```

На вход принимаются файлы с расширением `.puml`. По умолчанию результат пишется рядом с входным файлом.

## Ключи

| Ключ | Значение | По умолчанию |
| --- | --- | --- |
| `inputs` | один или несколько файлов `.puml` | обязателен |
| `-f`, `--format` | `sequencediagram` / `sd` или `mermaid` / `mm` | `sequencediagram` |
| `--suffix` | суффикс в имени результата | `-SD` или `-MM` по формату |
| `--extension` | расширение результата, с точкой или без | `.puml` или `.mmd` по формату |
| `-o`, `--output` | явный путь результата; только для одного входа | нет |
| `-q`, `--quiet` | не выводить предупреждения конвертации | выключено |
| `-h`, `--help` | показать справку | — |

## Форматы и имена файлов

| Формат | Ключ | Суффикс | Расширение | Пример |
| --- | --- | --- | --- | --- |
| sequencediagram.org | `-f sd` | `-SD` | `.puml` | `diagram-SD.puml` |
| Mermaid | `-f mm` | `-MM` | `.mmd` | `diagram-MM.mmd` |

`--suffix` и `--extension` переопределяют значения по умолчанию. Если у `--extension` нет ведущей точки, скрипт добавит её сам.

## Примеры

```powershell
# sequencediagram.org: рядом появится diagram-SD.puml
python platform/scripts/puml_to_sequencediagram.py diagram.puml

# Mermaid: рядом появится diagram-MM.mmd
python platform/scripts/puml_to_sequencediagram.py diagram.puml -f mermaid

# Mermaid, но с расширением .puml: diagram-MM.puml
python platform/scripts/puml_to_sequencediagram.py diagram.puml -f mm --extension .puml

# Явный путь результата
python platform/scripts/puml_to_sequencediagram.py diagram.puml -f mermaid -o out/diagram.mmd

# Несколько входных файлов
python platform/scripts/puml_to_sequencediagram.py a.puml b.puml -f sd

# Без предупреждений
python platform/scripts/puml_to_sequencediagram.py diagram.puml -f mermaid -q
```

## Поведение

- Существующий файл результата перезаписывается.
- Скрипт отказывается писать в входной файл.
- Если имя входного файла уже оканчивается на выбранный суффикс, выводится ошибка.
- `-o` нельзя использовать с несколькими входными файлами.
- При `-o` путь берётся как есть; `--suffix` и `--extension` не применяются.
- Предупреждения (удалённые `skinparam`, заменённые конструкции и т. п.) выводятся в stderr с номерами строк. Ключ `-q` их скрывает.
- В Mermaid подписи (заголовок, заметки, сообщения, названия участников) остаются обычным текстом: Mermaid понимает только `<br/>` и entity-коды вида `#59;`. Поэтому разметка PlantUML (`**жирный**`, `//курсив//`, `~~зачёркнутый~~`, `""моноширинный""`, теги `<b>`, `<i>`, `<u>`, `<color:...>` и подобные) снимается, а текст сохраняется. В готовой диаграмме теги не отображаются.
