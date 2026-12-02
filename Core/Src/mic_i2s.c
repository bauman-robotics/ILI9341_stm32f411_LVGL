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
static uint16_t mic_tx[512];             /* «тишина» для TX-половины           */
static uint16_t mic_rx[512];
static int mic_ready;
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

    /* PB4 — I2S3ext_SD: вход от микрофона, подтяжка вниз,
     * чтобы при отключённом микрофоне читались нули, а не шум. */
    gpio.Pin = GPIO_PIN_4;
    gpio.Mode = GPIO_MODE_AF_PP;
    gpio.Pull = GPIO_PULLDOWN;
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
    hi2s3.Init.DataFormat = (bits == 24) ? I2S_DATAFORMAT_24B : I2S_DATAFORMAT_16B;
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
    hi2s3.Init.DataFormat = I2S_DATAFORMAT_16B;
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
    SPI3->I2SPR = (37U & 0xFFU) | (1U << 8U);   /* ODD = 1, MCLK выключен */
    __HAL_I2S_ENABLE(&hi2s3);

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

void MIC_Report(void)
{
    if (!mic_ready) {
        char b[240];
        uint32_t i2sclk = HAL_RCCEx_GetPeriphCLKFreq(RCC_PERIPHCLK_I2S);
        uint32_t src = (uint32_t)__HAL_RCC_GET_I2S_SOURCE();
        int k = snprintf(b, sizeof(b),
                         "[MIC] не готов: stage=%lu err=%lu hwerr=0x%08lX "
                         "i2sclk=%lu src=%lu HSE=%lu PLLCFGR=0x%08lX "
                         "PLLI2SCFGR=0x%08lX DCKCFGR=0x%08lX\r\n",
                         (unsigned long)mic_stage, (unsigned long)mic_err,
                         (unsigned long)mic_hwerr,
                         (unsigned long)i2sclk, (unsigned long)src,
                         (unsigned long)HSE_VALUE,
                         (unsigned long)RCC->PLLCFGR,
                         (unsigned long)RCC->PLLI2SCFGR,
                         (unsigned long)RCC->DCKCFGR);
        if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
        return;
    }

    uint16_t n = sizeof(mic_rx) / sizeof(mic_rx[0]);
    int rc = MIC_Capture(mic_rx, n);
    if (rc != 0) {
        char b[64];
        int k = snprintf(b, sizeof(b), "[MIC] ошибка захвата %d\r\n", rc);
        if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
        return;
    }

    /* INMP441 отдаёт 24 бита в 32-битном слоте, старшие 16 бит в нашем слоте.
     * Считаем по «сырым» значениям: важно понять, есть ли вообще модуляция. */
    int16_t vmin = 32767, vmax = -32768;
    int64_t sum2 = 0;
    int zc = 0;
    int16_t prev = (int16_t)mic_rx[0];
    for (uint16_t i = 0; i < n; i++) {
        int16_t v = (int16_t)mic_rx[i];
        if (v < vmin) vmin = v;
        if (v > vmax) vmax = v;
        sum2 += (int32_t)v * v;
        if ((v >= 0) != (prev >= 0)) zc++;
        prev = v;
    }
    double rms = sqrt((double)sum2 / n);

    /* Раздельно по каналам: микрофон отдаёт данные только в свой слот
     * (L/R=GND → левый), второй канал будет нулевым. */
    int16_t lmin = 32767, lmax = -32768, rmin = 32767, rmax = -32768;
    for (uint16_t i = 0; i + 1 < n; i += 2) {
        int16_t l = (int16_t)mic_rx[i], r = (int16_t)mic_rx[i + 1];
        if (l < lmin) lmin = l;
        if (l > lmax) lmax = l;
        if (r < rmin) rmin = r;
        if (r > rmax) rmax = r;
    }
    char b[240];
    int k = snprintf(b, sizeof(b),
                     "[MIC] n=%u rms=%.1f zc=%d | L=%d..%d R=%d..%d | "
                     "сырые: %04X %04X %04X %04X %04X %04X\r\n",
                     (unsigned)n, rms, zc, lmin, lmax, rmin, rmax,
                     mic_rx[0], mic_rx[1], mic_rx[2], mic_rx[3],
                     mic_rx[4], mic_rx[5]);
    if (k > 0) chat_send_raw((const uint8_t *)b, (uint32_t)k);
}


/* Проверка линий без осциллографа: считаем, сколько раз менялись уровни
 * BCLK (PB3), WS (PA15) и сколько раз линия данных (PB4) была высокой.
 * Пины остаются в AF — входной регистр всё равно показывает уровень на ноге. */
void MIC_PinActivity(void)
{
    uint32_t bclk = 0, ws = 0, sd_high = 0;
    uint32_t prev_b = GPIOB->IDR & GPIO_PIN_3;
    uint32_t prev_a = GPIOA->IDR & GPIO_PIN_15;
    for (uint32_t i = 0; i < 200000U; i++) {
        uint32_t b = GPIOB->IDR;
        uint32_t a = GPIOA->IDR;
        if ((b & GPIO_PIN_3) != prev_b) { bclk++; prev_b = b & GPIO_PIN_3; }
        if ((a & GPIO_PIN_15) != prev_a) { ws++; prev_a = a & GPIO_PIN_15; }
        if (b & GPIO_PIN_4) sd_high++;
    }
    char buf[160];
    int k = snprintf(buf, sizeof(buf),
                     "[MIC] линии: BCLK(PB3) смен=%lu, WS(PA15) смен=%lu, "
                     "SD(PB4) высоких=%lu из 200000\r\n",
                     (unsigned long)bclk, (unsigned long)ws, (unsigned long)sd_high);
    if (k > 0) chat_send_raw((const uint8_t *)buf, (uint32_t)k);
}

#else  /* ENABLE_I2S_MIC == 0 */

void MIC_Init(void) { }
int  MIC_Capture(uint16_t *buf, uint16_t n) { (void)buf; (void)n; return -1; }
void MIC_Report(void) { }
void MIC_PinActivity(void) { }

#endif /* ENABLE_I2S_MIC */
