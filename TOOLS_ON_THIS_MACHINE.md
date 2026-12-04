# Инструменты на этой машине для проектов STM32 (шпаргалка агенту)

Машина: `ypc@fornex`. Документ для работы в **любой** папке с **любым**
проектом STM32 — ничего не привязано к репозиторию стенда и к его venv.
Проверено 2026-11-30.

---

## 1. Компилятор ARM (14.2.1)

Системного `arm-none-eabi-gcc` нет — используется распакованный набор:

```
/home/ypc/projects/07_Manipulator_no_BLDC_motors/.armgcc/root/usr/bin/arm-none-eabi-gcc
/home/ypc/projects/07_Manipulator_no_BLDC_motors/.armgcc/root/usr/bin/arm-none-eabi-size
/home/ypc/projects/07_Manipulator_no_BLDC_motors/.armgcc/root/usr/bin/arm-none-eabi-objcopy
                                         …-ar, …-as, …-objdump, …-gdb и т.д.
```
Это sysroot-раскладка, поэтому **звать компилятор напрямую нельзя** (не найдёт
`nano.specs`/`libc`). Есть готовая обёртка:

```
/home/ypc/projects/07_Manipulator_no_BLDC_motors/.armgcc/wrap/arm-none-eabi-gcc
```
Внутри:
```sh
R="/home/ypc/projects/07_Manipulator_no_BLDC_motors/.armgcc/root"
exec "$R/usr/bin/arm-none-eabi-gcc" --sysroot="$R" \
  -isystem "$R/usr/include/newlib" \
  -B"$R/usr/lib/arm-none-eabi/newlib/thumb/v7e-m+fp/hard/" "$@"
```
Обёртка использует абсолютные пути, поэтому **работает из любой папки**.
Проверено: `cd /tmp && PATH=…/.armgcc/wrap:$PATH arm-none-eabi-gcc -c t.c` → ок.

## 2. Как этим пользоваться в другом проекте

```bash
export ARM=/home/ypc/projects/07_Manipulator_no_BLDC_motors/.armgcc
export PATH=$ARM/wrap:$PATH
export CROSS_COMPILE=arm-none-eabi-

arm-none-eabi-gcc --version        # 14.2.1 20241119
cd /path/to/other-stm32-project && make -j8
```
Если проект ищет `arm-none-eabi-gcc` по своему пути — достаточно, чтобы обёртка
была первой в `PATH`. Если проект на CMake: `-DCMAKE_C_COMPILER=arm-none-eabi-gcc`
(подхватит обёртку из PATH).

## 3. Прошивка и отладка (системные, /usr/bin)

| инструмент | путь | версия |
|---|---|---|
| `st-info` | `/usr/bin/st-info` | 1.8.0 (`stlink-tools`) |
| `st-flash` | `/usr/bin/st-flash` | 1.8.0 |
| `st-util` (GDB-сервер) | `/usr/bin/st-util` | 1.8.0 |

```bash
st-info --probe                                   # найти ST-Link и чип
st-flash write build/app.bin 0x08000000           # прошить
st-flash reset
st-util -p 4242                                   # GDB-сервер (отладка)
```
Права на USB: если `libusb: -4` или `Found 0 stlink programmers` —
`sudo chmod 666 /dev/bus/usb/<bus>/<dev>` или udev-правило для `0483:*`.

## 4. Что ещё есть в системе
```
make     /usr/bin/make    4.4.1   ✓
cmake    /usr/bin/cmake   4.2.3   ✓
python3  /usr/bin/python3 3.14.4  ✓
git, curl, ffmpeg                 ✓
```
## 5. Чего НЕТ (при необходимости — доустановить, нужен root)
```
ninja        ✗   sudo apt install ninja-build
openocd      ✗   sudo apt install openocd
gdb-multiarch ✗  sudo apt install gdb-multiarch
gcc-arm-none-eabi (системный) ✗  sudo apt install gcc-arm-none-eabi
```

## 6. Отдельный (независимый) комплект
Если нельзя зависеть от репозитория стенда — скопировать набор один раз:
```bash
mkdir -p ~/opt && cp -r /home/ypc/projects/07_Manipulator_no_BLDC_motors/.armgcc ~/opt/arm-gnu-14.2
# поправить R= в ~/opt/arm-gnu-14.2/wrap/arm-none-eabi-gcc на новый путь,
# либо перегенерировать: запустить tools/build_firmware.sh в копии проекта
export ARM=$HOME/opt/arm-gnu-14.2
export PATH=$ARM/wrap:$PATH
```
Размер набора ~1.2 ГБ.

## 7. Мини-проверка (5 секунд)
```bash
export ARM=/home/ypc/projects/07_Manipulator_no_BLDC_motors/.armgcc
PATH=$ARM/wrap:$PATH arm-none-eabi-gcc --version   # 14.2.1
st-info --probe                                     # чип найден (если подключён)
```
