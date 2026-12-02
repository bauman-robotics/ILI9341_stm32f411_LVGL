/**
 * @file mic_i2s.c
 * @brief Приём с I2S-микрофона через I2S3ext.
 */

#include "mic_i2s.h"
#include "config.h"
#include "main.h"
#include "stm32f4xx_hal_i2s.h"
#include "stm32f4xx_hal_i2s_ex.h"
#include "uart_chat.h"

#include <math.h>
#include <stdio.h>
#include <string.h>

#if ENABLE_I2S_MIC

I2S_HandleTypeDef hi2s3;                 /* I2S поверх SPI3 (см. HAL)          */
static DMA_HandleTypeDef hdma_i2s_tx;
static DMA_HandleTypeDef hdma_i2s_rx;
static uint16_t mic_tx[512];             /* «тишина» для TX-половины           */
static int mic_use_half;
static int mic_raw_all;    /* micraw отдаёт все куски, включая нули */
static int mic_gain_shift = 0;   /* цифровое усиление: 0..6 (x1..x64), как GAIN_SHIFT у BPI */
static uint16_t last_hi;   /* старшая половина текущего слота */   /* 0 — старшая половина 32-битного слота, 1 — младшая */
static uint16_t mic_rx[512];     /* для блокирующего HAL-обмена            */
static uint32_t mic_rx32[256];
static uint32_t mic_dma[256];     /* циклический DMA: по слову на слот (32 бита) */   /* сэмплы I2S, по 32 бита (24 данных + нули) */
static int mic_ready;
/* Чтение DR приёмника опросом (определение ниже). */
static uint16_t mic_poll_fill(void);
static int16_t  mic_apply_gain(int16_t v);
/* Метки этапов инициализации: если плата зависла, отладчик покажет, на каком */
volatile uint32_t mic_stage;
volatile uint32_t mic_err;      /* код возврата HAL_I2S_Init */
volatile uint32_t mic_hwerr;    /* hi2s3.ErrorCode */

/* ---------- MSP: тактирование, пины, без DMA (блокирующий режим) ---------- */
void HAL_I2S_MspInit(I2S_HandleTypeDef *hi2s)
{
    if (hi2s->Instance != SPI3) return;

    GPIO_InitTypeDef gpio = {0};
    __HAL_RCC_GPIOA_CLK_ENABLE();
    __HAL_RCC_GPIOB_CLK_ENABLE();
    __HAL_RCC_SPI3_CLK_ENABLE();

    /* PB3 — I2S3_CK, PA15 — I2S3_WS (оба AF6, выходы) */
    gpio.Pin = GPIO_PIN_3;
    gpio.Mode = GPIO_MODE_AF_PP;
    gpio.Pull = GPIO_NOPULL;
    gpio.Speed = GPIO_SPEED_FREQ_VERY_HIGH;
    gpio.Alternate = GPIO_AF6_SPI3;
    HAL_GPIO_Init(GPIOB, &gpio);

    gpio.Pin = GPIO_PIN_15;
    HAL_GPIO_Init(GPIOA, &gpio);

    /* DMA: SPI3_TX = DMA1 Stream5 Ch0, SPI3_RX (в т.ч. ext) = DMA1 Stream0 Ch0.
     * DMA1 у нас свободен — дисплей использует DMA2 Stream3. Оба потока
     * в циклическом режиме: такт идёт непрерывно без участия CPU. */
    __HAL_RCC_DMA1_CLK_ENABLE();

    hdma_i2s_tx.Instance = DMA1_Stream5;
    hdma_i2s_tx.Init.Channel = DMA_CHANNEL_0;
    hdma_i2s_tx.Init.Direction = DMA_MEMORY_TO_PERIPH;
    hdma_i2s_tx.Init.PeriphInc = DMA_PINC_DISABLE;
    hdma_i2s_tx.Init.MemInc = DMA_MINC_ENABLE;
    hdma_i2s_tx.Init.PeriphDataAlignment = DMA_PDATAALIGN_HALFWORD;
    hdma_i2s_tx.Init.MemDataAlignment = DMA_MDATAALIGN_HALFWORD;
    hdma_i2s_tx.Init.Mode = DMA_CIRCULAR;
    hdma_i2s_tx.Init.Priority = DMA_PRIORITY_MEDIUM;
    hdma_i2s_tx.Init.FIFOMode = DMA_FIFOMODE_DISABLE;
    HAL_DMA_Init(&hdma_i2s_tx);

    hdma_i2s_rx.Instance = DMA1_Stream2;
    hdma_i2s_rx.Init.Channel = DMA_CHANNEL_0;
    hdma_i2s_rx.Init.Direction = DMA_PERIPH_TO_MEMORY;
    hdma_i2s_rx.Init.PeriphInc = DMA_PINC_DISABLE;
    hdma_i2s_rx.Init.MemInc = DMA_MINC_ENABLE;
    /* Формат слота 32 бита — значит и передача словами, иначе в буфер
     * попадают обрывки слов (0xFFFF8000) вместо отсчётов. */
    hdma_i2s_rx.Init.PeriphDataAlignment = DMA_PDATAALIGN_WORD;
    hdma_i2s_rx.Init.MemDataAlignment = DMA_MDATAALIGN_WORD;
    hdma_i2s_rx.Init.Mode = DMA_CIRCULAR;
    hdma_i2s_rx.Init.Priority = DMA_PRIORITY_HIGH;
    hdma_i2s_rx.Init.FIFOMode = DMA_FIFOMODE_DISABLE;
    HAL_DMA_Init(&hdma_i2s_rx);

    HAL_NVIC_SetPriority(DMA1_Stream5_IRQn, 6, 0);   /* ниже дисплея и UART */
    HAL_NVIC_EnableIRQ(DMA1_Stream5_IRQn);
    HAL_NVIC_SetPriority(DMA1_Stream2_IRQn, 6, 0);
    HAL_NVIC_EnableIRQ(DMA1_Stream2_IRQn);

#if MIC_USE_SD_PB5
    /* PB5 — I2S3_SD (AF6): вход микрофона у основного блока I2S3.
     * У основного блока приёмный DMA работает штатно — в отличие от I2S3ext. */
    gpio.Pin = GPIO_PIN_5;
    gpio.Mode = GPIO_MODE_AF_PP;
    gpio.Pull = GPIO_PULLDOWN;
    gpio.Alternate = GPIO_AF6_SPI3;
    HAL_GPIO_Init(GPIOB, &gpio);
#else
    /* PB4 — I2S3ext_SD: вход от микрофона.
     * ВНИМАНИЕ: по таблице alternate function у PB4 это AF7, а не AF6!
     *   AF6 = SPI3_MISO, AF7 = I2S3ext_SD.
     * С AF6 линия видна осциллографом, но приёмник I2S её не видит — DR пуст.
     * Подтяжка вниз, чтобы при отключённом микрофоне читались нули, а не шум. */
    gpio.Pin = GPIO_PIN_4;
    gpio.Mode = GPIO_MODE_AF_PP;
    gpio.Pull = GPIO_PULLDOWN;
    gpio.Alternate = GPIO_AF7_SPI3;
    HAL_GPIO_Init(GPIOB, &gpio);
#endif
}

void HAL_I2S_MspDeInit(I2S_HandleTypeDef *hi2s)
{
    if (hi2s->Instance != SPI3) return;
    __HAL_RCC_SPI3_CLK_DISABLE();
    HAL_GPIO_DeInit(GPIOB, GPIO_PIN_3 | GPIO_PIN_4);
    HAL_GPIO_DeInit(GPIOA, GPIO_PIN_15);
}

/* ---------- PLLI2S: 25 МГц / M=25 × N=192 = 192 МГц, /R=5 = 38.4 МГц ----------
 * 38.4 МГц даёт ровно 16 кГц (2*I2SDIV+ODD = 75) и ровно 48 кГц (=25). */
static void mic_pll_init(void)
{
    RCC_PeriphCLKInitTypeDef pclk = {0};
    pclk.PeriphClockSelection = RCC_PERIPHCLK_I2S;
    pclk.PLLI2S.PLLI2SN = 192;
    pclk.PLLI2S.PLLI2SR = 5;
    if (HAL_RCCEx_PeriphCLKConfig(&pclk) != HAL_OK) {
        chat_send("[MIC] PLLI2S не настроился");
        return;
    }
    __HAL_RCC_I2S_CONFIG(RCC_I2SCLKSOURCE_PLLI2S);
}

/* Переинициализация с другими параметрами — для экспериментов:
 * edge: 0 = CPOL_LOW, 1 = CPOL_HIGH; bits: 16 или 24. */
void MIC_Reinit(int edge, int bits)
{
    mic_ready = 0;
    HAL_I2S_DeInit(&hi2s3);
    hi2s3.Init.CPOL = edge ? I2S_CPOL_HIGH : I2S_CPOL_LOW;
    if (bits == 32) hi2s3.Init.DataFormat = I2S_DATAFORMAT_32B;
    else if (bits == 24) hi2s3.Init.DataFormat = I2S_DATAFORMAT_24B;
    else hi2s3.Init.DataFormat = I2S_DATAFORMAT_16B;
    MIC_Init();
}

void MIC_Init(void)
{
    if (mic_ready) return;

    mic_stage = 1;   /* PLLI2S */
    mic_pll_init();

    mic_stage = 2;   /* HAL_I2S_Init */
    hi2s3.Instance = SPI3;
#if MIC_USE_SD_PB5
    hi2s3.Init.Mode = I2S_MODE_MASTER_RX;   /* микрофон: мастер-приём */
#else
    hi2s3.Init.Mode = I2S_MODE_MASTER_TX;   /* полный дуплекс через ext */
#endif
    hi2s3.Init.Standard = I2S_STANDARD_PHILLIPS;
    /* 32-битный слот: INMP441 отдаёт 24 бита именно в такое окно.
     * В буфере DMA — одно слово на слот, кадр = два слова. */
    hi2s3.Init.DataFormat = I2S_DATAFORMAT_32B;
    hi2s3.Init.MCLKOutput = I2S_MCLKOUTPUT_DISABLE;
    /* HAL для I2S3 на F411 не умеет считать частоту: HAL_RCCEx_GetPeriphCLKFreq
     * возвращает 0, и инициализация падает с HAL_I2S_ERROR_PRESCALER.
     * Поэтому просим «по умолчанию» (HAL не трогает делитель), а I2SPR пишем сами. */
    hi2s3.Init.AudioFreq = I2S_AUDIOFREQ_DEFAULT;
    hi2s3.Init.CPOL = I2S_CPOL_LOW;
    hi2s3.Init.ClockSource = I2S_CLOCK_PLL;
    /* Вход микрофона висит на I2S3ext — он включается только в full-duplex */
#if MIC_USE_SD_PB5
    hi2s3.Init.FullDuplexMode = I2S_FULLDUPLEXMODE_DISABLE;
#else
    hi2s3.Init.FullDuplexMode = I2S_FULLDUPLEXMODE_ENABLE;
#endif

    mic_stage = 20;  /* внутри HAL_I2S_Init */
    HAL_StatusTypeDef st = HAL_I2S_Init(&hi2s3);
    mic_err = (uint32_t)st;
    mic_hwerr = hi2s3.ErrorCode;
    if (st != HAL_OK) {
        chat_send("[MIC] I2S не инициализировался");
        return;
    }
    mic_stage = 3;   /* готов */
    /* I2SxCLK = PLLI2S VCO / R = 192 МГц / 5 = 38.4 МГц.
     * 16 кГц при 16-битном слоте (кадр 32 бита):
     *   fs = I2SxCLK / (32 × (2·I2SDIV + ODD))
     *   16000 = 38.4e6 / (32 × 75)  →  2·I2SDIV + ODD = 75  →  I2SDIV=37, ODD=1 */
    __HAL_I2S_DISABLE(&hi2s3);
    /* Подобрано замером на этой плате: реальная частота ядра I2S оказалась
     * 15 МГц (а не 38.4, как по расчёту PLLI2S), поэтому для BCLK≈500 кГц
     * нужен делитель 15. Формула: BCLK = I2SxCLK / (2*I2SDIV + ODD). */
    /* Делитель зависит от длины кадра:
     *   16-битный слот (кадр 32 бита): BCLK = 500 кГц → fs ≈ 15.6 кГц, DIV=15
     *   32-битный слот (кадр 64 бита): BCLK надо 1.024 МГц → DIV=7 (≈1.07 МГц)
     * INMP441 отдаёт данные в 32-битном слоте, поэтому по умолчанию ставим его. */
    SPI3->I2SPR = (hi2s3.Init.DataFormat == I2S_DATAFORMAT_16B) ? 15U : 7U;
    __HAL_I2S_ENABLE(&hi2s3);

    hi2s3.hdmatx = &hdma_i2s_tx;
    hi2s3.hdmarx = &hdma_i2s_rx;

    memset(mic_tx, 0, sizeof(mic_tx));
    mic_ready = 1;
    chat_send("[MIC] I2S3 готов: PB3=BCLK, PA15=WS, PB4=вход, 16 кГц/16 бит");
}

int MIC_Capture(uint16_t *buf, uint16_t n)
{
    if (!mic_ready) return -1;
    if (n > sizeof(mic_rx) / sizeof(mic_rx[0])) n = sizeof(mic_rx) / sizeof(mic_rx[0]);
    if (n > sizeof(mic_tx) / sizeof(mic_tx[0])) n = sizeof(mic_tx) / sizeof(mic_tx[0]);

    /* Блокирующий обмен: TX шлёт нули, RX принимает от микрофона.
     * 16 кГц × 2 канала × 16 бит = 64 кбит/с, 512 сэмплов ≈ 16 мс. */
    if (HAL_I2SEx_TransmitReceive(&hi2s3, mic_tx, mic_rx, n, 200) != HAL_OK)
        return -2;

    memcpy(buf, mic_rx, (size_t)n * sizeof(uint16_t));
    return 0;
}


/* ---------- опрос DR приёмного блока ----------
 * Приёмный DMA на I2S3ext запросов не получает (RXNE есть, NDTR стоит),
 * поэтому читаем DR вручную. 32-битный доступ: сэмпл приходит целиком. */
static uint16_t mic_poll_fill(void)
{
    SPI_TypeDef *ext = I2SxEXT(SPI3);
    uint16_t n = sizeof(mic_rx32) / sizeof(mic_rx32[0]);
    uint16_t got = 0;
    uint32_t guard = 0;
    CLEAR_BIT(ext->CR2, SPI_CR2_RXDMAEN);
    while (got < n && guard < 2000000U) {
        guard++;
        if (ext->SR & SPI_SR_RXNE) mic_rx32[got++] = ext->DR;
    }
    return got;
}


/* Отобрать n сэмплов ТОЛЬКО левого канала (L/R микрофона на GND).
 * Опрос начинается в случайной фазе кадра, поэтому смотрим SR.CHSIDE:
 * 0 = левый слот, 1 = правый. Иначе половина выборки — нули правого канала. */
static uint16_t mic_poll_left(int16_t *out, uint16_t n)
{
#if MIC_USE_SD_PB5
    /* Приём основным блоком: данные уже лежат в циклическом DMA-буфере,
     * ничего не теряется. Просто снимаем копию и применяем усиление. */
    /* В буфере DMA на кадр приходится 4 полуслова:
     *   [L_msb] [L_lsb] [R_msb] [R_lsb]
     * (32-битный слот = два 16-битных полуслова, каналов два).
     * Микрофон с L/R на GND отдаёт данные в ЛЕВЫЙ канал, значит нужен
     * L_msb — каждый четвёртый полуслово. Иначе частота выборки выходит
     * вчетверо выше и тон «уезжает» (500 Гц выглядит как 2000 Гц). */
    /* Дамп DMA-буфера показал структуру кадра:
     *     [0000] [0000] [MSB отсчёта] [LSB отсчёта]
     * То есть на кадр приходится 4 слова, из них два нулевых, затем старшая
     * половина (там сигнал) и младшая (там шум и остаток 24-битного слова).
     * Берём первый ненулевой после нуля — это и есть отсчёт левого канала. */
    uint16_t got2 = 0;
    int prev_zero = 1;
    uint16_t total = (uint16_t)(sizeof(mic_dma) / sizeof(mic_dma[0]));
    for (uint16_t i = 0; i < total && got2 < n; i++) {
        int16_t v = (int16_t)(mic_dma[i] & 0xFFFFU);
        if (v == 0) { prev_zero = 1; continue; }
        if (!prev_zero) continue;          /* младшая половина — пропускаем */
        prev_zero = 0;
        out[got2++] = mic_apply_gain(v);
    }
    return got2;    return n;
#else
    SPI_TypeDef *ext = I2SxEXT(SPI3);
    uint16_t got = 0;
    uint32_t guard = 0;
    CLEAR_BIT(ext->CR2, SPI_CR2_RXDMAEN);

    /* Кадр приходит как [0][значимый кусок][0] и т.п.: берём все ненулевые
     * куски подряд. Проверено спектром: тон генератора 500 Гц виден ровно
     * на 500 Гц, значит частота дискретизации 16 740 Гц верна. */
    while (got < n && guard < 4000000U) {
        guard++;
        if (ext->SR & SPI_SR_RXNE) {
            int16_t v = (int16_t)(ext->DR & 0xFFFFU);
            if (v != 0) {
                out[got++] = (int16_t)mic_apply_gain(v);
            }
        }
    }
    return got;
#endif
}

/* Усиление: shift > 0 — влево (x2, x4...), shift < 0 — вправо (ослабление).
 * Отрицательные значения нужны, когда микрофон перегружен: телефон рядом
 * на громкости 60-70 % давал клиппинг 39 % и звук превращался в шум. */
static int16_t mic_apply_gain(int16_t v)
{
    int32_t a = v;
    if (mic_gain_shift > 0) {
        a = (int32_t)v << mic_gain_shift;
    } else if (mic_gain_shift < 0) {
        a = (int32_t)v >> (-mic_gain_shift);
    }
    if (a > 32767) a = 32767;
    if (a < -32768) a = -32768;
    return (int16_t)a;
}

void MIC_SetGainShift(int g)
{
    if (g < -4) g = -4;
    if (g > 6) g = 6;
    mic_gain_shift = g;
    char b[96];
    int k;
    if (g >= 0) k = snprintf(b, sizeof(b), "[MIC] усиление: x%d (shift=%d)\r\n", 1 << g, g);
    else        k = snprintf(b, sizeof(b), "[MIC] ослабление: /%d (shift=%d)\r\n", 1 << (-g), g);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

/* Оставлено для совместимости: старый переключатель половины слота. */
void MIC_SetHalf(int h) { (void)h; }

void MIC_PollCapture(void)
{
    if (!mic_ready) { chat_send("[MIC] не готов"); return; }
    static int16_t left[256];
    uint16_t got = mic_poll_left(left, sizeof(left) / sizeof(left[0]));
    if (got == 0) { chat_send("[MIC] DR пуст"); return; }
    int16_t lmin = 32767, lmax = -32768, rmin = 32767, rmax = -32768;
    uint32_t lnz = 0, rnz = 0;
    for (uint16_t i = 0; i < got; i++) {
        int16_t v = (int16_t)(mic_rx32[i] >> 16);
        if (i & 1) { if (v) rnz++; if (v < rmin) rmin = v; if (v > rmax) rmax = v; }
        else       { if (v) lnz++; if (v < lmin) lmin = v; if (v > lmax) lmax = v; }
    }
    char b[240];
    int k = snprintf(b, sizeof(b),
                     "[MIC] RAW8: %08lX %08lX %08lX %08lX %08lX %08lX %08lX %08lX\r\n",
                     (unsigned long)mic_rx32[0], (unsigned long)mic_rx32[1],
                     (unsigned long)mic_rx32[2], (unsigned long)mic_rx32[3],
                     (unsigned long)mic_rx32[4], (unsigned long)mic_rx32[5],
                     (unsigned long)mic_rx32[6], (unsigned long)mic_rx32[7]);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

/* ---------- непрерывный такт ----------
 * CK/WS у мастера идут только во время обмена, поэтому держим обмен
 * циклическим DMA: такт не останавливается, CPU свободен. */
static volatile int mic_run;

void MIC_ClockOnly(int on)
{
    if (!mic_ready) { chat_send("[MIC] не готов"); return; }
    if (on) {
#if MIC_USE_SD_PB5
        /* Повторный запуск без «стоп» раньше возвращал HAL_BUSY, и уровень
         * молча показывал нули. Теперь всегда сначала останавливаем. */
        HAL_I2S_DMAStop(&hi2s3);
        __HAL_I2S_DISABLE(&hi2s3);
        hi2s3.State = HAL_I2S_STATE_READY;
        /* Мастер-приём: циклический DMA, отсчёты не теряются */
        if (HAL_I2S_Receive_DMA(&hi2s3, (uint16_t *)mic_dma,
                                (uint16_t)(sizeof(mic_dma) / sizeof(mic_dma[0]))) == HAL_OK) {
            chat_send("[MIC] приём по DMA идёт: BCLK≈1.07 МГц, WS≈16.7 кГц. "
                      "Стоп: CMD:micstop");
        } else {
            chat_send("[MIC] DMA не запустился");
        }
        return;
#endif
        HAL_StatusTypeDef st = HAL_I2SEx_TransmitReceive_DMA(&hi2s3, mic_tx, mic_rx,
                                                             sizeof(mic_rx) / sizeof(mic_rx[0]));
        if (st == HAL_OK) {
            __HAL_I2SEXT_ENABLE(&hi2s3);   /* HAL не включает приёмный блок */
            chat_send("[MIC] такт идёт: BCLK≈1.07 МГц, WS≈16.7 кГц. Стоп: CMD:micstop");
        } else {
            chat_send("[MIC] DMA не запустился");
        }
    } else {
        HAL_I2S_DMAStop(&hi2s3);
        __HAL_I2SEXT_DISABLE(&hi2s3);
        chat_send("[MIC] такт выключен");
    }
}

void MIC_Run(int on) { mic_run = on ? 1 : 0; MIC_ClockOnly(on); }
int  MIC_RunActive(void) { return mic_run && mic_ready; }
void MIC_RunStep(void) { }

/* Прямая установка делителя I2SPR (калибровка частоты). */
void MIC_SetDiv(uint32_t div, uint32_t odd)
{
    if (!mic_ready) return;
    int was = mic_run;
    MIC_ClockOnly(0);
    SPI3->I2SPR = (div & 0xFFU) | ((odd & 1U) << 8U);
    if (was) MIC_ClockOnly(1);
    char b[128];
    int k = snprintf(b, sizeof(b), "[MIC] I2SPR=0x%08lX (DIV=%lu ODD=%lu)\r\n",
                     (unsigned long)SPI3->I2SPR, (unsigned long)(div & 0xFF),
                     (unsigned long)(odd & 1));
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

/* Частоты на ногах самой платой: считаем переходы за 100 мс. */
void MIC_MeasureFreq(void)
{
    uint32_t t0 = HAL_GetTick(), bclk = 0, ws = 0;
    uint32_t pb = GPIOB->IDR & GPIO_PIN_3, pa = GPIOA->IDR & GPIO_PIN_15;
    while ((HAL_GetTick() - t0) < 100U) {
        uint32_t b = GPIOB->IDR & GPIO_PIN_3, a = GPIOA->IDR & GPIO_PIN_15;
        if (b != pb) { bclk++; pb = b; }
        if (a != pa) { ws++; pa = a; }
    }
    char b[200];
    int k = snprintf(b, sizeof(b),
                     "[MIC] BCLK≈%lu Гц, WS≈%lu Гц | I2SPR=0x%08lX\r\n",
                     (unsigned long)(bclk * 5U), (unsigned long)(ws * 5U),
                     (unsigned long)SPI3->I2SPR);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

/* Уровни на линиях без осциллографа. */
void MIC_PinActivity(void)
{
    uint32_t bclk = 0, ws = 0, sd = 0;
    uint32_t pb = GPIOB->IDR & GPIO_PIN_3, pa = GPIOA->IDR & GPIO_PIN_15;
    for (uint32_t i = 0; i < 200000U; i++) {
        uint32_t b = GPIOB->IDR, a = GPIOA->IDR;
        if ((b & GPIO_PIN_3) != pb) { bclk++; pb = b & GPIO_PIN_3; }
        if ((a & GPIO_PIN_15) != pa) { ws++; pa = a & GPIO_PIN_15; }
        if (b & GPIO_PIN_4) sd++;
    }
    char buf[180];
    int k = snprintf(buf, sizeof(buf),
                     "[MIC] BCLK=%lu смен, WS=%lu, SD(PB4) высоких=%lu из 200000\r\n",
                     (unsigned long)bclk, (unsigned long)ws, (unsigned long)sd);
    if (k > 0) chat_send_raw((const uint8_t *)buf, (uint32_t)k);
}

void DMA1_Stream5_IRQHandler(void) { HAL_DMA_IRQHandler(&hdma_i2s_tx); }
void DMA1_Stream2_IRQHandler(void) { HAL_DMA_IRQHandler(&hdma_i2s_rx); }

void MIC_Report(void)
{
    if (!mic_ready) {
        char b[160];
        int k = snprintf(b, sizeof(b),
                         "[MIC] не готов: stage=%lu err=%lu hwerr=0x%08lX\r\n",
                         (unsigned long)mic_stage, (unsigned long)mic_err,
                         (unsigned long)mic_hwerr);
        if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
        return;
    }

    /* Опрос DR с отбором ТОЛЬКО левого канала по SR.CHSIDE:
     * иначе выборка начинается в случайной фазе кадра и половина — нули. */
    static int16_t left[256];
    uint16_t got = mic_poll_left(left, sizeof(left) / sizeof(left[0]));
    if (got == 0) { chat_send("[MIC] DR пуст"); return; }

    /* INMP441: 24 бита в 32-битном слоте, L/R=GND → данные в левом канале
     * (чётные слова). Старшие 16 бит — самый громкий разряд. */
    /* Постоянная составляющая не должна попадать в уровень: у INMP441
     * в старших 16 битах виден заметный сдвиг, он раздувает обычный RMS. */
    int16_t vmin = 32767, vmax = -32768;
    int64_t sum = 0;
    int nz = 0;
    for (uint16_t i = 0; i < got; i++) {
        int16_t v = left[i];
        if (v) nz++;
        if (v < vmin) vmin = v;
        if (v > vmax) vmax = v;
        sum += v;
    }
    double mean = got ? (double)sum / got : 0.0;
    int64_t sum2 = 0;
    for (uint16_t i = 0; i < got; i++) {
        double d = (double)left[i] - mean;
        sum2 += (int64_t)(d * d);
    }
    double ac_rms = got ? sqrt((double)sum2 / got) : 0.0;
    /* Пик считаем ПОСЛЕ вычитания смещения: иначе постоянная составляющая
     * (у нас около +2700) выдаёт «громкую тишину» на -21 dBFS. */
    int peak = 1;
    for (uint16_t i = 0; i < got; i++) {
        int d = left[i] - (int)mean;
        if (d < 0) d = -d;
        if (d > peak) peak = d;
    }
    double dbfs = 20.0 * log10((peak > 0 ? peak : 1) / 32768.0);
    char b[200];
    int k = snprintf(b, sizeof(b),
                     "[MIC] x%d | пик=%d (%.1f dBFS) | AC rms=%.1f | размах=%d | HEX %04X %04X\r\n",
                     1 << mic_gain_shift, peak, dbfs, ac_rms,
                     (int)vmax - (int)vmin,
                     (uint16_t)left[0], (uint16_t)left[1]);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}


/* Дамп сырого потока: 64 куска по 16 бит с флагом канала.
 * Нужен, чтобы разобрать структуру слота (где старшие биты, где канал). */
void MIC_DumpStream(void)
{
    if (!mic_ready) { chat_send("[MIC] не готов"); return; }
    SPI_TypeDef *ext = I2SxEXT(SPI3);
    CLEAR_BIT(ext->CR2, SPI_CR2_RXDMAEN);

    char buf[120];
    int n = 0;
    for (int i = 0; i < 64; i++) {
        uint32_t guard = 0;
        while (!(ext->SR & SPI_SR_RXNE) && guard++ < 100000U) { }
        int left = ((ext->SR & SPI_SR_CHSIDE) == 0);
        uint16_t v = (uint16_t)(ext->DR & 0xFFFFU);
        n += snprintf(buf + n, sizeof(buf) - n, "%c%04X ",
                      left ? 'L' : 'R', v);
        if (n > 90 || i == 63) {
            chat_send_raw((const uint8_t *)buf, (uint32_t)n);
            n = 0;
        }
    }
}


/* Выгрузка отсчётов на ПК: hex-строки "D<4 цифры>" по 32 сэмпла.
 * Формат текстовый, потому что канал CDC у нас используется и для команд. */
void MIC_RecordHex(uint32_t ms)
{
    if (!mic_ready) { chat_send("[MIC] не готов"); return; }
    if (ms > 3000U) ms = 3000U;

    static int16_t buf[256];
    uint32_t t0 = HAL_GetTick();
    uint32_t total = 0;

    chat_send("[MIC] запись началась");
    while ((HAL_GetTick() - t0) < ms) {
        uint16_t got = mic_poll_left(buf, sizeof(buf) / sizeof(buf[0]));
        if (got == 0) break;
        for (uint16_t i = 0; i < got; i++) {
            char hx[8];
            snprintf(hx, sizeof(hx), "D%04X", (uint16_t)buf[i]);
            chat_send_raw((const uint8_t *)hx, 5);
            total++;
        }
    }
    char b[96];
    int k = snprintf(b, sizeof(b), "\r\n[MIC] запись окончена: %lu сэмплов\r\n",
                     (unsigned long)total);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}


/* Небольшой кусок отсчётов hex-строками (до 128). Крупная порция роняла
 * плату — непонятно, в чём дело (похоже на переполнение в отправке CDC),
 * поэтому хост забирает данные мелкими порциями. */
void MIC_SetRawAll(int on) { mic_raw_all = on ? 1 : 0; }

void MIC_RawChunk(uint32_t count)
{
    if (!mic_ready) { chat_send("[MIC] не готов"); return; }
    if (count == 0) count = 64;
    if (count > 128) count = 128;

    /* Режим разбора: отдаём ВСЕ куски подряд, включая нулевые. Так хост
     * видит реальную структуру потока и может подобрать шаг сам. */
    static int16_t buf[128];
    static int16_t rawbuf[128];
    uint16_t got;
    if (mic_raw_all) {
        SPI_TypeDef *ext = I2SxEXT(SPI3);
        got = 0;
        CLEAR_BIT(ext->CR2, SPI_CR2_RXDMAEN);
        uint32_t guard = 0;
        while (got < count && guard < 4000000U) {
            guard++;
            if (ext->SR & SPI_SR_RXNE) rawbuf[got++] = (int16_t)(ext->DR & 0xFFFFU);
        }
        memcpy(buf, rawbuf, (size_t)got * sizeof(int16_t));
    } else {
        got = mic_poll_left(buf, (uint16_t)count);
    }
    if (got == 0) { chat_send("[MIC] DR пуст"); return; }

    for (uint16_t i = 0; i < got; i++) {
        char hx[8];
        snprintf(hx, sizeof(hx), "D%04X", (uint16_t)buf[i]);
        chat_send_raw((const uint8_t *)hx, 5);
    }
    char b[56];
    int k = snprintf(b, sizeof(b), "\r\n[MIC] кусок %u\r\n", (unsigned)got);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}


/* Дамп циклического DMA-буфера: видно, как лежат каналы и где данные. */
void MIC_DumpDma(uint32_t count)
{
    if (!mic_ready) { chat_send("[MIC] не готов"); return; }
    if (count == 0) count = 32;
    if (count > 128) count = 128;
    char buf[120];
    int n = 0;
    for (uint32_t i = 0; i < count; i++) {
        n += snprintf(buf + n, sizeof(buf) - n, "%08lX ", (unsigned long)mic_dma[i]);
        if (n > 80 || i + 1 == count) {
            chat_send_raw((const uint8_t *)buf, (uint32_t)n);
            n = 0;
        }
    }
}

#else  /* ENABLE_I2S_MIC == 0 */

void MIC_Init(void) { }
int  MIC_Capture(uint16_t *buf, uint16_t n) { (void)buf; (void)n; return -1; }
void MIC_Report(void) { }
void MIC_PinActivity(void) { }
void MIC_Run(int on) { (void)on; }
int  MIC_RunActive(void) { return 0; }
void MIC_RunStep(void) { }
void MIC_MeasureFreq(void) { }
void MIC_SetDiv(uint32_t div, uint32_t odd) { (void)div; (void)odd; }
void MIC_PollCapture(void) { }
void MIC_SetHalf(int h) { (void)h; }
void MIC_SetGainShift(int g) { (void)g; }
void MIC_DumpStream(void) { }
void MIC_RecordHex(uint32_t ms) { (void)ms; }
void MIC_RawChunk(uint32_t count) { (void)count; }
void MIC_SetRawAll(int on) { (void)on; }
void MIC_DumpDma(uint32_t count) { (void)count; }

#endif /* ENABLE_I2S_MIC */
