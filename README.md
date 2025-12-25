# Цифровые часы и Touchscreen на STM32F411 с LVGL и ILI9341 дисплеем

Этот проект демонстрирует работу с библиотекой LVGL на примере цифровых часов и полнофункционального touchscreen интерфейса, реализованных на плате Blackpill с микроконтроллером STM32F411CEU6 (корпус LQFP48) и использованием SPI дисплея ILI9341 с touchscreen XPT2046. Проект разработан для демонстрации возможностей STM32 + LVGL без использования операционной системы.

## Описание проекта

Проект реализует функциональные цифровые часы с отображением времени в формате HH:MM:SS и полнофункциональную поддержку touchscreen. Используется:
- **STM32F411CEU6** (максимальная частота 100MHz, используется 96MHz Cortex-M4, Flash 512KB, RAM 128KB) - частота 96MHz выбрана для делителя тактирования USB
- **ILI9341 дисплей** (320x240, SPI интерфейс, 16-bit RGB565, питание 3.3V от платы Blackpill)
- **XPT2046 touchscreen** (12-bit ADC, SPI интерфейс, совместный с дисплеем)
- **LVGL v9.0.0** для графического интерфейса
- **HAL драйверы** STM32F4
- **Bare-metal реализация** (без RTOS)

## Особенности

- Высокая производительность (>60 FPS)
- Частичная отрисовка экрана (partial rendering) - обновляются только измененные области, в отличие от попиксельной отрисовки всего экрана
- DMA для SPI передачи
- Использование HAL драйверов STM32F4 для периферии
- Стабильная работа 24/7
- Низкое потребление ресурсов (~165KB Flash, ~103KB RAM)
- Рабочая частота SPI для дисплея: 24MHz
- Настройки памяти в STM32CubeMX: подобраны для LVGL (динамическая память, виджеты), USB CDC (буферы) и SPI DMA
- Stack_Size = 0x1000;  /* 4KB - увеличено для USB */
- Heap_Size = 0x2000;   /* 8KB - увеличено для LVGL и USB */

## Схема подключения

### SPI1 для дисплея
- MOSI: PA7
- MISO: PA6
- SCK: PA5
- CS: PB0
- DC: PA4
- RST: PB1
- BACK_LIGHT: PC14 (подсветка)

### SPI2 для тачскрина
- MOSI: PB15
- MISO: PB14
- SCK: PB13
- CS: PB13 (T_CS)
- IRQ: PB9 (T_IRQ)

### UART для отладки
- TX: PA9
- RX: PA10

### USB CDC
- DM: PA11
- DP: PA12

### SWD
- SWDIO: PA13
- SWCLK: PA14

### Светодиод
- LED: PC13

## Инструменты разработки

Проект разработан с использованием следующих инструментов на Linux:

- **STM32CubeMX**: Для генерации базового HAL кода и конфигурации периферии
- **VSCode**: Как основная IDE с расширениями для C/C++ и ARM
- **arm-none-eabi-gcc**: Компилятор для ARM Cortex-M микроконтроллеров
- **OpenOCD/GDB**: Для отладки через SWD интерфейс
- **st-flash**: Для прошивки устройства через ST-Link
- **Makefile**: Для автоматизации сборки проекта

## Сборка и установка

### Требования
- **ОС**: Linux (рекомендуется Ubuntu/Debian)
- **Компилятор**: arm-none-eabi-gcc (версия 9+)
- **Инструменты**: make, st-flash, screen (для UART)
- **Аппаратура**: ST-Link V2/V3 для прошивки и отладки

### Сборка проекта
```bash
# Клонирование репозитория
git clone https://github.com/bauman-robotics/ILI9341_stm32f411_LVGL.git
cd ILI9341_stm32f411_LVGL

# Скачивание LVGL (если отсутствует)
# Скачиваем релиз LVGL v9.0.0
wget https://github.com/lvgl/lvgl/archive/refs/tags/v9.0.0.zip
unzip v9.0.0.zip
mv lvgl-9.0.0 lvgl
rm v9.0.0.zip

# Сборка
make clean
make

# Проверка размера
arm-none-eabi-size build/LGVL_STM32F411.elf
```

### Прошивка устройства
Проект использует ST-Link V2/V3 программатор для прошивки через SWD интерфейс.

SWD пины:
- SWDIO: PA13
- SWCLK: PA14
- NRST (Reset)
- GND
- 3.3V (опционально)

```bash
# Подключите STM32 через ST-Link
st-flash write build/LGVL_STM32F411.bin 0x08000000
```

### Отладка
```bash
# Подключение к UART (115200 бод)
screen /dev/ttyACM0 115200

# Или через PuTTY (Virtual COM Port)
```

## Структура проекта

```
ILI9341_stm32f411_LVGL/
├── Core/                    # Исходный код приложения
│   ├── Inc/                # Заголовочные файлы
│   │   ├── config.h              # Конфигурация экранов
│   │   ├── touchscreen.h         # Touchscreen API
│   │   ├── lvgl_touchscreen.h    # LVGL touchscreen драйвер
│   │   └── test_touchscreen_screen.h # Тестовый экран
│   └── Src/                # Исходные файлы
│       ├── touchscreen.c         # Touchscreen драйвер
│       ├── lvgl_touchscreen.c    # LVGL интеграция
│       ├── test_touchscreen_screen.c # Тестовый экран с кнопками
│       └── touchscreen_calibration_screen.c # Калибровочный экран
├── Drivers/                # HAL драйверы STM32F4
├── lvgl/                   # Библиотека LVGL v9.0.0
├── info/                   # Документация проекта (29 файлов)
│   ├── 29_touchscreen_implementation_summary.md # Резюме touchscreen
│   └── ...                 # Документация разработки
├── build/                  # Скомпилированные файлы
├── .mxproject             # STM32CubeIDE проект
├── LGVL_STM32F411.ioc     # STM32CubeMX конфигурация
├── Makefile               # Скрипт сборки
├── STM32F411CEUx_FLASH.ld # Линкер скрипт
└── startup_stm32f411xe.s  # Стартовый код
```

## Конфигурация

Основные настройки находятся в `config_clock.h`:

```c
// Цвета и шрифты (BRG порядок)
#define CLOCK_BG_COLOR           lv_color_make(0, 0, 0)        // Черный фон
#define CLOCK_TEXT_COLOR         lv_color_make(0, 255, 0)      // красный 
#define CLOCK_TEXT_COLOR         lv_color_make(255, 0, 0)      // синий    
#define CLOCK_TEXT_COLOR         lv_color_make(0, 0, 240)     // зеленый 

#define CLOCK_FONT              &lv_font_montserrat_30       // Шрифт 30pt

// Таймеры
#define CLOCK_UPDATE_INTERVAL_MS 1000  // Обновление каждую секунду

// Функции (для будущих версий)
#define CLOCK_ENABLE_FPS_MONITOR 1    // Монитор FPS
#define CLOCK_ENABLE_FAST_MODE   1    // Быстрый режим
#define CLOCK_ENABLE_ANIMATIONS  1    // Анимации
```

## Производительность

- **FPS**: >60 при нормальном режиме
- **Время обновления**: <1ms для цифр
- **CPU загрузка**: <5%
- **Память**: 165KB Flash, 103KB RAM

## Touchscreen поддержка

Проект включает полную поддержку resistive touchscreen XPT2046/MSP2807 с точной калибровкой и интеграцией в LVGL.

### Возможности touchscreen:
- **12-bit разрешение ADC** для высокой точности позиционирования
- **Определение силы нажатия** (4 уровня чувствительности)
- **Калибровка координат** с учетом физической ориентации
- **LVGL интеграция** для использования в GUI приложениях
- **Детальная отладка** с логированием по UART

### Тестовые экраны:
- **SCREEN_ID_TEST_TOUCHSCREEN (4)**: Экран с 3 кнопками и логами касаний
- **SCREEN_ID_TOUCHSCREEN_CALIBRATION (5)**: Калибровочный экран с точками

### Выбор активного экрана:
```c
// В config.h выбрать один из экранов:
// #define ACTIVE_SCREEN_COUNTER
// #define ACTIVE_SCREEN_HELLO_WORLD
// #define ACTIVE_SCREEN_KEYBOARD
// #define ACTIVE_SCREEN_TEST_TOUCHSCREEN       // Тестовый экран с кнопками
#define ACTIVE_SCREEN_TOUCHSCREEN_CALIBRATION  // Калибровочный экран
```

### UART логи при работе:
```
Hello_UART
Active Screen: Touchscreen Calibration Screen (ID: 5)
RAW: X=29952, Y=27904 | CAL: X=0, Y=17 | PRESS=9472
[LVGL_TS] X=319 Y=222 (corrected from 0,17)
```

### Калибровка touchscreen:
- **RAW координаты**: аппаратные значения (3840-29952)
- **CAL координаты**: калиброванные для дисплея (0-319, 0-239)
- **LVGL координаты**: финальные для LVGL фреймворка

### Использование в коде:
```c
// Инициализация
Touchscreen_Init();
lvgl_touchscreen_init();

// Чтение координат
int32_t x, y;
if (Touchscreen_ReadXY(&x, &y)) {
    // Координаты в диапазоне 0-319, 0-239
}
```

## Разработка

Проект разработан поэтапно согласно документации в папке `info/`:
1. Планирование архитектуры
2. Настройка STM32CubeMX
3. Интеграция LVGL
4. Реализация Hello World
5. Создание часов
6. Оптимизация и анализ
7. **Реализация touchscreen** (XPT2046 драйвер, калибровка, LVGL интеграция)
8. **Создание тестовых экранов** (калибровочный экран, экран с кнопками)

## Возможности расширения

- Добавление аналоговых часов
- Масштабирование текста (x2-x4)
- Анимации и эффекты
- Управление яркостью подсветки
- USB команды управления
- Сохранение настроек в EEPROM

## Устранение неисправностей

### Экран остается пустым
- Проверьте подтяжку GPIO_PULLUP на SPI пинах (PA5, PA6, PA7)
- Убедитесь в правильности подключения дисплея
- Проверьте напряжение питания (3.3V)

### Часы не обновляются
- Проверьте работу системного таймера TIM2
- Убедитесь в правильности вызова `lv_timer_handler()`

### Низкая производительность
- Включите DMA для SPI передач
- Увеличьте буферы LVGL
- Оптимизируйте частоту SPI

## Лицензия

Проект распространяется под лицензией MIT.

## Контакты

Проект разработан для демонстрации возможностей STM32 + LVGL.

Для вопросов и предложений: создайте Issue в репозитории.
