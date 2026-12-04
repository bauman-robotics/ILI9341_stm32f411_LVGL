# Инструменты: что где лежит и чем пользоваться

## 1. Сборка и прошивка

| | |
|---|---|
| Тулчейн | `/home/ypc/projects/07_Manipulator_no_BLDC_motors/.armgcc/wrap` (обёртка над arm-none-eabi-*) |
| Сборка вручную | `cd ILI9341_stm32f411_LVGL && PATH=/home/ypc/projects/07_Manipulator_no_BLDC_motors/.armgcc/wrap:$PATH make -j4` |
| Через супервизор | `POST /api/build` (то же, но с логом в JSON) |
| Прошивка | `POST /api/flash {"build":true,"verify":true,"reset":true}` |
| Результат | `build/LGVL_STM32F411.elf`, `.bin`, `.hex` |

Типичный размер: флеш ~332 КБ, RAM занято ~124 КБ, свободно ~7 КБ.

## 2. Супервизор (доступ к железу)

Запускается **в обычном терминале пользователя** (в песочнице агента нет
`/dev/bus/usb` и `/dev/ttyACM0`):

```bash
cd /home/ypc/projects/31_Dsh_ili9341_stm32f411
./1_supervisor_start.sh      # порт 8095
./0_supervisor_stop.sh
```

Подробности и все маршруты — `03_supervisor.md`.

## 3. Веб-интерфейс (GUI)

```bash
./2_webui_start.sh           # http://127.0.0.1:8077
./3_webui_stop.sh
```

Вкладки: Консоль, Команды, README, Картинка, Конфиг, **Звук**, Снимок.
Прямая ссылка на вкладку: `http://127.0.0.1:8077/#mic`.

Важно: после правок `webui/app.py` или `static/index.html` GUI надо
**перезапустить** — иначе работает старый код. Порт может остаться занятым
старым процессом; тогда `ss -ltnp | grep 8077`.

## 4. Отладчик (SWD)

st-util поднимается супервизором по требованию:

```
POST /api/debug/attach      → подключиться
POST /api/debug/halt|resume
POST /api/debug/regs        → все регистры ядра (PC, SP, LR)
POST /api/debug/read        {address:"0x20000000", size:4}
POST /api/debug/write       {address, hex}
POST /api/debug/faults      → CFSR/HFSR/MMFAR/BFAR
POST /api/debug/close       → закрыть и погасить st-util
```

Особенность: st-util держит порт, поэтому **перед прошивкой** надо вызвать
`/api/debug/close`, иначе `flash` падает.

`gdb-multiarch` на машине нет — вместо него в супервизоре свой минимальный
клиент GDB Remote Serial Protocol.

## 5. Логический анализатор (Saleae Logic, 8 каналов)

| | |
|---|---|
| Устройство | `0925:3881 Lakeview Research Saleae Logic` |
| Софт | **портативный** `07_Manipulator_no_BLDC_motors/tools/sigrok/run.sh` (sigrok-cli 0.7.2) |
| Прошивка | там же: `firmware/fx2lafw-saleae-logic.fw` |
| udev | `/etc/udev/rules.d/60-saleae-logic.rules` уже стоит |
| PulseView | `/usr/bin/pulseview` (для ручного просмотра) |

Захват через супервизор:

```
GET  /api/logic/status        → видит ли устройство
POST /api/logic/capture {"samplerate":"12m","samples":60000,
                         "channels":"D0,D1,D2,D3,D4,D5,D6,D7"}
```

Файл кладётся в `data/logic/logic_*.csv`. Разбор:

```bash
python3 ILI9341_stm32f411_LVGL/tools/logic_decode.py data/logic/X.csv \
        --bclk D2 --ws D0 --sd D4 --rate 12000000
```

**Важно:** каналы подключены не по порядку! Фактически:
`D2 = BCLK (PB3)`, `D0 = WS (PA15)`, `D4 = SD (PB5)`.
Проверять активные линии так: захват всех 8 и подсчёт переходов на канал.

## 6. Камера (смотрит на экран)

```
GET  /api/camera/list
POST /api/camera/grab {"device":"/dev/video0","frames":8}
```

Снимки кладутся в `data/camera/*.jpg`. Используется, чтобы показать, что
на экране (фото для README, проверка отрисовки).

## 7. Звук на хосте (генератор и эталонный приёмник)

- Генератор: `paplay data/tmp/tone500.wav` — работает из песочницы
  (PulseAudio/PipeWire), `aplay` тоже есть.
- Сгенерировать тон: numpy → WAV 48 кГц, 16 бит.
- Эталонный приёмник — микрофон веб-камеры:

```bash
parec --device=alsa_input.usb-Sonix_Technology_Co.__Ltd._USB_2.0_Camera-02.mono-fallback \
      --format=s16le --rate=48000 --channels=1 --raw > data/tmp/cam.pcm
```

Проверено: веб-камера слышит сгенерированный тон **ровно на 500.0 Гц**.
Плата динамики ноутбука не слышит (стоит далеко) — тон надо подавать
рядом с платой (телефон).

## 8. Хост-скрипты в репозитории

| Файл | Назначение |
|---|---|
| `tools/img_send.py` | отправка картинки на экран по COBS |
| `tools/mic_rec.py` | запись WAV с микрофона платы |
| `tools/logic_decode.py` | разбор CSV логического анализатора |
| `tools/mic_stream.py` | непрерывный поток с платы → WAV + спектр (`--tone` для оценки сигнал/фон) |
| `tools/i2s_from_logic.py` | отсчёты и спектр прямо из захвата анализатора (проверка без прошивки) |
| `demo/demo_play.py` | проигрывание сценариев демо |

## 9. Python-окружение

- Проект: `/home/ypc/projects/31_Dsh_ili9341_stm32f411/.venv`
  (fastapi, uvicorn, httpx, pyserial, pillow, numpy, pypdf, fonttools).
- Запуск: `.venv/bin/python …`.
- `numpy` уже установлен — им считаются спектры.
- Системный python — 3.14, без numpy.

## 10. Браузер для снимков GUI

Chromium от Playwright:
`/home/ypc/.cache/ms-playwright/chromium-1234/chrome-linux64/chrome`

Запуск: `--headless=new --no-sandbox --disable-dev-shm-usage
--user-data-dir=<временный каталог в проекте> --screenshot=out.png URL`
(каталог данных указывать обязательно, иначе падает).

## 11. Даты и файлы, которые нельзя терять

| Файл | Что внутри |
|---|---|
| `ILI9341_stm32f411_LVGL/info/43_audio_handoff.md` | передача по звуку (подробно) |
| `ILI9341_stm32f411_LVGL/info/42_peer_uart.md` | линк со вторым МК |
| `ILI9341_stm32f411_LVGL/info/41_optimization_log.md` | журнал оптимизаций: что приняли, что отклонили |
| `ILI9341_stm32f411_LVGL/README.md` | описание проекта и цифры ресурсов |
| `ILI9341_stm32f411_LVGL/CHANGELOG.md` | история изменений |
