/**
 * @file touchscreen.c
 * @brief Touchscreen driver implementation for XPT2046/MSP2807
 */

#include "touchscreen.h"
#include "spi.h"

// XPT2046 команды
#define CMD_X_READ  0x90  // Чтение X координаты (12 бит)
#define CMD_Y_READ  0xD0  // Чтение Y координаты (12 бит)
#define CMD_Z1_READ 0xB0  // Чтение давления Z1
#define CMD_Z2_READ 0xC0  // Чтение давления Z2
#define CMD_TEMP0_READ 0x84 // Чтение температуры (опционально)

// Калибровочные коэффициенты (обновлены на основе реальных данных из логов)
#define X_MIN 3840   // Минимальное X из логов (0x0F*256 ≈ 3840)
#define X_MAX 29952  // Максимальное X из логов (0x75*256 ≈ 29952)
#define Y_MIN 3840   // Минимальное Y из логов
#define Y_MAX 29952  // Максимальное Y из логов
#define DISPLAY_WIDTH  320
#define DISPLAY_HEIGHT 240

// CS пин
#define TS_CS_PORT GPIOB
#define TS_CS_PIN  GPIO_PIN_13

// IRQ пин
#define TS_IRQ_PORT GPIOB
#define TS_IRQ_PIN  GPIO_PIN_9





/**
 * @brief Чтение 16-битного значения ADC от XPT2046 (адаптировано из ILI9341_Touchscreen)
 * @param channel Команда канала (CMD_X_READ, CMD_Y_READ, etc.)
 * @return 16-битное значение
 */
static uint16_t Touchscreen_ReadADC(uint8_t channel) {
    // CS низкий для всей транзакции
    HAL_GPIO_WritePin(TS_CS_PORT, TS_CS_PIN, GPIO_PIN_RESET);

    // Отправляем команду
    uint8_t cmd_dummy;
    HAL_SPI_TransmitReceive(&hspi2, &channel, &cmd_dummy, 1, 10);

    // Читаем 2 байта данных (16 бит) как в ILI9341_Touchscreen
    uint8_t data_bytes[2] = {0x00, 0x00};
    uint8_t rx_bytes[2];
    HAL_SPI_TransmitReceive(&hspi2, data_bytes, rx_bytes, 2, 10);

    // CS высокий
    HAL_GPIO_WritePin(TS_CS_PORT, TS_CS_PIN, GPIO_PIN_SET);

    // Собираем 16-битное значение (старший байт первый)
    uint16_t result = (rx_bytes[0] << 8) | rx_bytes[1];

    return result;
}

/**
 * @brief Инициализация тачскрина
 */
void Touchscreen_Init(void) {
    // GPIO для CS уже настроен в spi.c для SPI2
    // IRQ пин уже настроен в spi.c как вход

    // Убедимся что CS в высоком состоянии
    HAL_GPIO_WritePin(TS_CS_PORT, TS_CS_PIN, GPIO_PIN_SET);
}

/**
 * @brief Проверка касания экрана
 * @return 1 если нажат, 0 если нет
 */
uint8_t Touchscreen_IsPressed(void) {
    // IRQ низкий = касание
    return (HAL_GPIO_ReadPin(TS_IRQ_PORT, TS_IRQ_PIN) == GPIO_PIN_RESET) ? 1 : 0;
}

/**
 * @brief Чтение координат с преобразованием
 * @param x Указатель на X координату (0-319)
 * @param y Указатель на Y координату (0-239)
 * @return 1 если успешно, 0 если ошибка
 */
uint8_t Touchscreen_ReadXY(int32_t *x, int32_t *y) {
    if (!Touchscreen_IsPressed()) {
        return 0; // Нет касания
    }

    // Чтение сырых значений
    uint16_t x_raw = Touchscreen_ReadADC(CMD_X_READ);
    uint16_t y_raw = Touchscreen_ReadADC(CMD_Y_READ);

    // Калибровка для touchscreen с началом координат в правом нижнем углу
    // Левый верхний угол дисплея (0,0) соответствует максимальным значениям touchscreen
    if (x_raw < X_MIN) x_raw = X_MIN;
    if (x_raw > X_MAX) x_raw = X_MAX;
    *x = DISPLAY_WIDTH - 1 - (int32_t)((x_raw - X_MIN) * DISPLAY_WIDTH / (X_MAX - X_MIN));

    if (y_raw < Y_MIN) y_raw = Y_MIN;
    if (y_raw > Y_MAX) y_raw = Y_MAX;
    *y = DISPLAY_HEIGHT - 1 - (int32_t)((y_raw - Y_MIN) * DISPLAY_HEIGHT / (Y_MAX - Y_MIN));

    // Ограничение диапазона
    if (*x < 0) *x = 0;
    if (*x >= DISPLAY_WIDTH) *x = DISPLAY_WIDTH - 1;
    if (*y < 0) *y = 0;
    if (*y >= DISPLAY_HEIGHT) *y = DISPLAY_HEIGHT - 1;

    return 1;
}

/**
 * @brief Чтение силы нажатия
 * @param pressure Указатель на значение давления (0-4095)
 * @param touch_type Указатель на тип нажатия (0=нет, 1=легкое, 2=среднее, 3=сильное)
 * @return 1 если успешно, 0 если ошибка
 */
uint8_t Touchscreen_ReadPressure(uint16_t *pressure, uint8_t *touch_type) {
    if (!Touchscreen_IsPressed()) {
        *pressure = 0;
        *touch_type = 0; // Нет касания
        return 0;
    }

    // Чтение значения Z1 (давление)
    uint16_t z1 = Touchscreen_ReadADC(CMD_Z1_READ);

    // Для простоты используем Z1 как показатель давления
    // Правильная формула: pressure = (Z1 - Z2) / (Z1 + Z2), но требует чтения Z2
    *pressure = z1;

    // Определение типа нажатия по силе
    if (z1 < 500) {
        *touch_type = 1; // Легкое нажатие
    } else if (z1 < 1500) {
        *touch_type = 2; // Среднее нажатие
    } else {
        *touch_type = 3; // Сильное нажатие
    }

    return 1;
}

/**
 * @brief Чтение всех данных: координаты + давление + тип нажатия
 * @param x Указатель на X координату (0-319)
 * @param y Указатель на Y координату (0-239)
 * @param pressure Указатель на значение давления (0-4095)
 * @param touch_type Указатель на тип нажатия (0=нет, 1=легкое, 2=среднее, 3=сильное)
 * @return 1 если успешно, 0 если ошибка
 */
uint8_t Touchscreen_ReadAllData(int32_t *x, int32_t *y, uint16_t *pressure, uint8_t *touch_type) {
    if (!Touchscreen_ReadXY(x, y)) {
        *pressure = 0;
        *touch_type = 0;
        return 0;
    }

    return Touchscreen_ReadPressure(pressure, touch_type);
}

/**
 * @brief Чтение сырых значений для отладки
 * @param x_raw Указатель на сырое X
 * @param y_raw Указатель на сырое Y
 */
void Touchscreen_TestReadRaw(uint16_t *x_raw, uint16_t *y_raw) {
    if (!Touchscreen_IsPressed()) {
        *x_raw = 0;
        *y_raw = 0;
        return;
    }

    *x_raw = Touchscreen_ReadADC(CMD_X_READ);
    *y_raw = Touchscreen_ReadADC(CMD_Y_READ);
}
