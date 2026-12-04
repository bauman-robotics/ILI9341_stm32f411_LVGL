# Супервизор проекта 31_Dsh_ili9341_stm32f411

Локальный HTTP-сервис на `127.0.0.1:8095`, который делает за агента то, что
агенту в песочнице недоступно: работает с ST-Link, читает UART-переходник и
собирает прошивку. Сделан по образцу
`07_Manipulator_no_BLDC_motors/Py_motor_controller/supervisor/supervisor.py`
(те же имена `/api/stlink/*`, каталог `data/debug`, журнал `audit.log`), но
только на стандартной библиотеке — на этой машине нет системных
`fastapi`/`uvicorn` (они живут в venv привода), а `pyserial` есть.

## Скрипты

```bash
./supervisor_start.sh          # поднять (http://127.0.0.1:8095) + pidfile + лог
./supervisor_stop.sh           # остановить (TERM → /api/shutdown → KILL)
SUP_PORT=8096 ./supervisor_start.sh   # другой порт
```

`supervisor_start.sh` печатает сводку: pid, найден ли ST-Link (модель, серийник),
какие есть UART-порты, размер/CRC последней сборки.

Запускать **в обычном терминале**: в песочнице агента `/dev` изолирован, поэтому
там супервизор не увидит ни программатор, ни переходник (проверено — в песочнице
`st-info --probe` даёт `Found 0 stlink programmers`, libusb error −4).

## Раскладка

```
supervisor/
├── supervisor.py        # сам сервис
├── data/debug/          # дампы из флеша и .bin для прошивки
├── logs/supervisor.log  # stderr/stdout процесса
├── logs/audit.log       # JSONL: кто, что, когда, результат
└── run/supervisor.pid
```

## API

| Метод | Путь | Тело | Что делает |
|---|---|---|---|
| GET | `/` | — | список маршрутов |
| GET | `/api/ping` | — | `{ok, pid}` |
| GET | `/api/status` | — | pid, ST-Link (с кэшем 5 с), порты, последняя сборка |
| GET | `/api/stlink/probe` | — | `st-info --probe` |
| POST | `/api/stlink/read` | `{address,size,name}` | дамп в `data/debug/<name>` |
| POST | `/api/stlink/write` | `{name,address}` | записать файл из `data/debug` |
| POST | `/api/stlink/reset` | `{serial?}` | сброс МК |
| GET | `/api/ports` | — | `/dev/ttyUSB*`, `/dev/ttyACM*` + `by-id` |
| POST | `/api/uart/capture` | `{port,sec,baud,reset,delay}` | лог UART (sec ≤ 60) |
| POST | `/api/build` | `{jobs?}` | `make -j8` в `ILI9341_stm32f411_LVGL` |
| POST | `/api/flash` | `{build,verify,reset,name}` | сборка → запись → сверка → сброс |
| POST | `/api/shutdown` | — | остановить сервис |

Адрес/размер — строки в hex (`"0x80000"`), как у st-flash. Имя файла —
`[A-Za-z0-9_.-]{1,60}`. Порт UART — только `/dev/ttyUSB\d+` или `/dev/ttyACM\d+`.

### Примеры

```bash
# состояние
curl -s http://127.0.0.1:8095/api/status | python3 -m json.tool

# сбросить плату и снять баннер UART
curl -s -X POST http://127.0.0.1:8095/api/uart/capture \
     -H 'Content-Type: application/json' \
     -d '{"port":"/dev/ttyUSB0","sec":4,"reset":true}'

# собрать, прошить и сверить прошивку с флешем
curl -s -X POST http://127.0.0.1:8095/api/flash \
     -H 'Content-Type: application/json' \
     -d '{"build":true,"verify":true,"reset":true}'

# дамп флеша
curl -s -X POST http://127.0.0.1:8095/api/stlink/read \
     -H 'Content-Type: application/json' \
     -d '{"address":"0x08000000","size":"0x80000","name":"dump_full.bin"}'
```

## Что именно проверяет `/api/flash`

1. `make -j8` с компилятором из `07_Manipulator_no_BLDC_motors/.armgcc`
   (`PATH=$ARM/wrap:$PATH`, `ARM=$ARM`);
2. копирует `build/LGVL_STM32F411.bin` в `data/debug/` с меткой времени;
3. `st-flash write` по `0x08000000`;
4. читает образ обратно и сравнивает **побайтово** (st-flash проверяет только
   то, что сам записал);
5. `st-flash reset`, если `reset` не выключен.

Ответ — `{"ok":true, "size":…, "crc32":…, "steps":[…]}`; в `steps` видно
результат каждой стадии и текст ошибки, если что-то отвалилось.

## Ограничения

* Один ST-Link — операции с ним сериализованы внутренним локом; UART тоже
  (второй запрос во время чтения получит `UART уже читается другим запросом`).
* Порт, занятый другой программой (монитор, веб-интерфейс привода), открыть не
  выйдет — pyserial вернёт `SerialException`, она попадёт в `detail`.
* Сервис слушает только loopback; аутентификации нет.
