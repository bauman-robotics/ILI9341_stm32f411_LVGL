/**
 * @file lvgl_port.h
 * @brief LVGL HAL port header for STM32F411 with ILI9341 display
 */

#ifndef LVGL_PORT_H
#define LVGL_PORT_H

#ifdef __cplusplus
extern "C" {
#endif

/* Includes ------------------------------------------------------------------*/
#include "lvgl.h"

/* Exported functions ------------------------------------------------------- */
void lvgl_init(void);
void lvgl_tick_inc(uint32_t tick_period_ms);
void create_hello_world_screen(void);

#ifdef __cplusplus
}
#endif

#endif /* LVGL_PORT_H */
