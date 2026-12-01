/**
 * @file lvgl_touchscreen.c
 * @brief LVGL touchscreen driver for XPT2046
 */

#include "lvgl.h"
#include "touchscreen.h"
#include "config.h"
#include "src/indev/lv_indev_private.h"   /* long_press_time/repeat_time */
#include <stdio.h>
#include <string.h>

// Extern UART handle
extern UART_HandleTypeDef huart1;

/**
 * @brief LVGL touchscreen read callback
 * @param indev LVGL input device
 * @param data Input data structure
 */
void lvgl_touchscreen_read(lv_indev_t *indev, lv_indev_data_t *data) {
    int32_t x, y;

    // Читаем координаты из touchscreen драйвера
    if (Touchscreen_ReadXY(&x, &y)) {
        /* Touchscreen_ReadXY() уже отдаёт координаты экрана (калибровка
         * 5x4 в touchscreen.c), поэтому инверсия осей здесь НЕ нужна.
         * Раньше тут было 319-x и 239-y — остаток от времён, когда драйвер
         * отдавал зеркальные координаты; на клавиатуре это переворачивало
         * экран по обеим осям (исторические коммиты «Need mirror»). */
        data->point.x = x;
        data->point.y = y;
        data->state = LV_INDEV_STATE_PRESSED;

        // Debug log for LVGL touchscreen
        static int counter = 0;
        if (counter++ % 10 == 0) {  // Log every 10th event to avoid spam
            char buf[64];
            sprintf(buf, "[LVGL_TS] X=%ld Y=%ld (corrected from %ld,%ld)\r\n", data->point.x, data->point.y, x, y);
            HAL_UART_Transmit(&huart1, (uint8_t*)buf, strlen(buf), 10);
        }
    } else {
        // Касания нет
        data->state = LV_INDEV_STATE_RELEASED;
    }
}

/**
 * @brief Initialize LVGL touchscreen driver
 * @return Pointer to created input device
 */
lv_indev_t* lvgl_touchscreen_init(void) {
    // Создаем input device
    lv_indev_t *indev = lv_indev_create();

    // Настраиваем как pointer (touchscreen)
    lv_indev_set_type(indev, LV_INDEV_TYPE_POINTER);

    // Устанавливаем callback функцию чтения
    lv_indev_set_read_cb(indev, lvgl_touchscreen_read);

    /* Убираем «щедрый» автоповтор LVGL: 400 мс удержания давали 2-4 лишних
     * символа на клавиатуре (замерено: 14 повторов из 68 нажатий). */
    indev->long_press_time        = TOUCH_LONG_PRESS_MS;
    indev->long_press_repeat_time = TOUCH_LONG_PRESS_REPEAT_MS;

    return indev;
}
