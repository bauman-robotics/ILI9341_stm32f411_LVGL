# Супервизор: как устроен и как с ним работать

## Что это

HTTP-обёртка над железом. У него есть доступ к `/dev/bus/usb` (ST-Link,
логический анализатор), `/dev/ttyACM0`, `/dev/video0` и к тулчейну.
Агент в песочнице этих устройств не видит, поэтому **все операции с
железом — через супервизор по HTTP на `127.0.0.1:8095`**.

Держит порт открытым постоянно (`uart_tap` с фоновым читателем и кольцевым
буфером 64 КБ), поэтому данные не теряются между запросами.

## Запуск и остановка

Запускать **в обычном терминале пользователя**, не из песочницы агента:

```bash
cd /home/ypc/projects/31_Dsh_ili9341_stm32f411
./1_supervisor_start.sh      # http://127.0.0.1:8095
./0_supervisor_stop.sh
```

- PID-файл: `supervisor/run/supervisor.pid`
- Логи: `supervisor/logs/supervisor.log`, `audit.log`
- Правки `supervisor/supervisor.py` вступают в силу **только после
  перезапуска** — это делает пользователь.

Внутри песочницы агента супервизор не видит USB (пишет
`Failed to open USB device …`), поэтому не пытайся поднять его сам ради
железа — попроси пользователя.

## Базовые проверки

```bash
curl -s http://127.0.0.1:8095/api/ping          # жив ли
curl -s http://127.0.0.1:8095/api/status        # состояние и порты
curl -s http://127.0.0.1:8095/api/ports         # список /dev/ttyACM*, /dev/ttyUSB*
```

Типовые ответы:

- `{"ok": true, "pid": …}` — работает;
- `Connection refused` — не запущен, просить пользователя;
- `"ports": []` — плата не перечислена: проверить USB-кабель (бывает,
  что при перепайке отходит; при этом прошивка работает от ST-Link 3.3 В,
  но USB-устройства нет).

## Маршруты (все, что реально использовались)

### Сборка и прошивка

| | |
|---|---|
| `POST /api/build` | `make -j8` в `ILI9341_stm32f411_LVGL`, возвращает `ok`, `size`, `log_tail` |
| `POST /api/flash` | `{"build":true,"verify":true,"reset":true}` — сборка (опционально), прошивка, сверка CRC, сброс |
| `POST /api/stlink/reset` | `{"ok":true}` — сброс МК |

Перед прошивкой вызывать `POST /api/debug/close`, иначе ST-Link занят.

### UART / USB CDC

| | |
|---|---|
| `POST /api/uart/write` | `{port, baud, text}` или `{port, baud, hex}` |
| `POST /api/uart/pull` | `{port, baud, from}` → `{text, from, to, bytes, dropped}` |
| `POST /api/uart/capture` | `{port, sec, baud}` — снимок за интервал |

`from` — смещение в кольцевом буфере; `to` возвращается, чтобы в следующий
раз читать только новое. Ответы платы приходят с задержкой до ~2 с,
поэтому ждать по тексту, а не по времени.

### Отладка (SWD)

`/api/debug/attach|halt|resume|regs|faults|read|write|close`

### Логический анализатор

| | |
|---|---|
| `GET /api/logic/status` | sigrok-cli, прошивка fx2lafw, устройства, результат `--scan` |
| `POST /api/logic/capture` | `{samplerate, samples, channels}` → CSV в `data/logic/` |

Используется портативный `07_Manipulator_no_BLDC_motors/tools/sigrok/run.sh`
с драйвером `fx2lafw`.

### Камера

`GET /api/camera/list`, `POST /api/camera/grab {device, frames}` → JPG в
`data/camera/`.

### Прочее

- `GET /api/shutdown` — остановить супервизор;
- `GET /api/ping` — проверка живости.

## Команды платы (по CDC), которые нужны чаще всего

Шлются как текст с переводом строки: `{"text": "CMD:mic\n"}`.

| Команда | Что делает |
|---|---|
| `CMD:micrun` / `CMD:micstop` | включить/выключить приём (DMA). **После прошивки обязательно `micrun`** |
| `CMD:mic` | уровень: пик, dBFS, AC rms, размах |
| `CMD:micgain -4..6` | усиление/ослабление (2^shift) |
| `CMD:micrec <мс>` | выгрузка отсчётов hex-строками `Dxxxx` |
| `CMD:micraw <n>` | кусок до 128 отсчётов |
| `CMD:micdma <n>` | дамп кольцевого DMA-буфера |
| `CMD:micseq` | счётчики прерываний HT/TC |
| `CMD:micdump` | сырой поток кусков с флагами L/R |
| `CMD:micfreq` | измерение BCLK/WS самой платой |
| `CMD:peer` / `CMD:peerping` | линк со вторым МК (USART2) |
| `CMD:mem` | куча LVGL (`lv_mem_monitor`) |
| `CMD:calinfo` | информация о калибровке тача |
| `CMD:menu`, `CMD:clock`, `CMD:cube`, `CMD:keyboard`, `CMD:calib`, `CMD:text` | переключение экранов |

## Грабли

1. `api/flash` с `"build":true` иногда падает, хотя отдельный `/api/build`
   проходит. Обход: сначала `POST /api/build`, затем
   `POST /api/flash {"build":false,…}`.
2. `api/logic/status` и `api/debug/*` требуют, чтобы супервизор был
   запущен пользователем (в песочнице USB недоступен).
3. `ports: []` при живом МК — почти всегда кабель USB.
4. Вывод платы буферизуется: минимум 1.5–2 с на ответ.
