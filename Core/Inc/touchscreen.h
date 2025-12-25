/**
 * @file touchscreen.h
 * @brief Touchscreen driver header for XPT2046/MSP2807
 */

#ifndef TOUCHSCREEN_H
#define TOUCHSCREEN_H

#include "stm32f4xx_hal.h"
#include <stdint.h>

// API функции
void Touchscreen_Init(void);
uint8_t Touchscreen_IsPressed(void);
uint8_t Touchscreen_ReadXY(int32_t *x, int32_t *y);

// Новые функции для давления
uint8_t Touchscreen_ReadPressure(uint16_t *pressure, uint8_t *touch_type);
uint8_t Touchscreen_ReadAllData(int32_t *x, int32_t *y, uint16_t *pressure, uint8_t *touch_type);

// Для отладки
void Touchscreen_TestReadRaw(uint16_t *x_raw, uint16_t *y_raw);

#endif /* TOUCHSCREEN_H */
