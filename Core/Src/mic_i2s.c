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
static uint16_t last_hi;   /* старшая половина текущего слота */   /* 0 — старшая половина 32-битного слота, 1 — младшая */
static uint16_t mic_rx[512];     /* для блокирующего HAL-обмена            */
static uint32_t mic_rx32[256];   /* сэмплы I2S, по 32 бита (24 данных + нули) */
static int mic_ready;
/* Чтение DR приёмника опросом (определение ниже). */
static uint16_t mic_poll_fill(void);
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

    hdma_i2s_rx.Instance = DMA1_Stream0;
    hdma_i2s_rx.Init.Channel = DMA_CHANNEL_0;
    hdma_i2s_rx.Init.Direction = DMA_PERIPH_TO_MEMORY;
    hdma_i2s_rx.Init.PeriphInc = DMA_PINC_DISABLE;
    hdma_i2s_rx.Init.MemInc = DMA_MINC_ENABLE;
    hdma_i2s_rx.Init.PeriphDataAlignment = DMA_PDATAALIGN_HALFWORD;
    hdma_i2s_rx.Init.MemDataAlignment = DMA_MDATAALIGN_HALFWORD;
    hdma_i2s_rx.Init.Mode = DMA_CIRCULAR;
    hdma_i2s_rx.Init.Priority = DMA_PRIORITY_HIGH;
    hdma_i2s_rx.Init.FIFOMode = DMA_FIFOMODE_DISABLE;
    HAL_DMA_Init(&hdma_i2s_rx);

    HAL_NVIC_SetPriority(DMA1_Stream5_IRQn, 6, 0);   /* ниже дисплея и UART */
    HAL_NVIC_EnableIRQ(DMA1_Stream5_IRQn);
    HAL_NVIC_SetPriority(DMA1_Stream0_IRQn, 6, 0);
    HAL_NVIC_EnableIRQ(DMA1_Stream0_IRQn);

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
    hi2s3.Init.Mode = I2S_MODE_MASTER_TX;
    hi2s3.Init.Standard = I2S_STANDARD_PHILLIPS;
    hi2s3.Init.DataFormat = I2S_DATAFORMAT_32B;   /* INMP441: 24 бита в 32-битном слоте */
    hi2s3.Init.MCLKOutput = I2S_MCLKOUTPUT_DISABLE;
    /* HAL для I2S3 на F411 не умеет считать частоту: HAL_RCCEx_GetPeriphCLKFreq
     * возвращает 0, и инициализация падает с HAL_I2S_ERROR_PRESCALER.
     * Поэтому просим «по умолчанию» (HAL не трогает делитель), а I2SPR пишем сами. */
    hi2s3.Init.AudioFreq = I2S_AUDIOFREQ_DEFAULT;
    hi2s3.Init.CPOL = I2S_CPOL_LOW;
    hi2s3.Init.ClockSource = I2S_CLOCK_PLL;
    /* Вход микрофона висит на I2S3ext — он включается только в full-duplex */
    hi2s3.Init.FullDuplexMode = I2S_FULLDUPLEXMODE_ENABLE;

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
    SPI_TypeDef *ext = I2SxEXT(SPI3);
    uint16_t got = 0;
    uint32_t guard = 0;
    static int half = 0;   /* 0 — старшая половина слота, 1 — младшая */
    half = 0;
    CLEAR_BIT(ext->CR2, SPI_CR2_RXDMAEN);

    /* Пересинхронизация: ждём перехода на левый слот, чтобы half стартовал
     * с начала кадра, иначе первый сэмпл может оказаться младшей половиной. */
    {
        int prev = -1;
        while (guard < 200000U) {
            guard++;
            if (ext->SR & SPI_SR_RXNE) {
                int left = ((ext->SR & SPI_SR_CHSIDE) == 0);
                (void)ext->DR;
                if (left && prev == 1) break;
                prev = left;
            }
        }
        guard = 0;
    }

    while (got < n && guard < 4000000U) {
        guard++;
        if (ext->SR & SPI_SR_RXNE) {
            int left = ((ext->SR & SPI_SR_CHSIDE) == 0);
            uint32_t w = ext->DR;
            if (left) {
                /* Слот приходит двумя 16-битными доступами: старшая половина
                 * и младшая. Склеиваем в 24-битное значение, как в рабочем
                 * проекте (int32 → >>8 → усиление → >>8). */
                if (mic_use_half == 0) {
                    /* собираем только старшую половину (режим отладки) */
                    out[got++] = (int16_t)(w & 0xFFFFU);
                } else {
                    if (half == 0) {
                        last_hi = (uint16_t)(w & 0xFFFFU);
                    } else if (got < n) {
                        int32_t v24 = ((int32_t)last_hi << 8) |
                                      ((int32_t)(w & 0xFFFFU) >> 8);
                        if (v24 & 0x00800000) v24 -= 0x01000000;   /* знак */
                        /* усиление ×32 как GAIN_SHIFT=5, с насыщением */
                        int32_t a = v24 * 32;
                        if (a > 8388607) a = 8388607;
                        if (a < -8388608) a = -8388608;
                        out[got++] = (int16_t)(a >> 8);
                    }
                }
                half ^= 1;
            }
        }
    }
    return got;
}


/* Выбрать, какую половину 32-битного слота читать: 0 — старшую, 1 — младшую. */
void MIC_SetHalf(int h)
{
    mic_use_half = h & 1;
    char b[96];
    int k = snprintf(b, sizeof(b), "[MIC] половина слота: %d\r\n", mic_use_half);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}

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
void DMA1_Stream0_IRQHandler(void) { HAL_DMA_IRQHandler(&hdma_i2s_rx); }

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
    char b[230];
    int k = snprintf(b, sizeof(b),
                     "[MIC] n=%u | размах=%d | смещение=%.0f | AC rms=%.1f\r\n"
                     "[MIC] HEX: %04X %04X %04X %04X %04X %04X %04X %04X\r\n",
                     (unsigned)got, (int)vmax - (int)vmin, mean, ac_rms,
                     (uint16_t)left[0], (uint16_t)left[1], (uint16_t)left[2],
                     (uint16_t)left[3], (uint16_t)left[4], (uint16_t)left[5],
                     (uint16_t)left[6], (uint16_t)left[7]);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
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

#endif /* ENABLE_I2S_MIC */
