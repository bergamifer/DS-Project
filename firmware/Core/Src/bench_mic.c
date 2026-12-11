/**
 * @file bench_mic.c
 * @brief Micrófono de banco (DS12, MK1 en I2S2). Ver bench_mic.h: qué es y por qué.
 *
 * Por registros y no con el HAL: el módulo I2S del HAL no está en el repo
 * (Drivers/ no trae stm32h7xx_hal_i2s.c) y lo que hace falta son veinte líneas
 * de configuración. Las referencias son del RM0433 (SPI/I2S, DMA, DMAMUX, RCC).
 */

#include "bench_mic.h"

#if BOARD_HAS_BENCH_MIC

#include "stm32h7xx_hal.h"
#include "mic_sync.h"

/* Dos palabras de 32 bits por trama (izquierda, derecha). RAM_D2 porque el DMA
 * no llega a la DTCM; alineado a 32 como todos los buffers de DMA del repo. */
static int32_t anillo[BENCH_MIC_ANILLO * 2u] __attribute__((section(".dma_buffer"), aligned(32)));

static mic_sync_t sinc;
static volatile uint8_t  ranura = 0xFFu;     /* 0xFF: todavía no se sabe */
static volatile uint32_t desbordes = 0;

/* Medidor de nivel, acumulado entre dos llamadas a BenchMic_Nivel. */
static volatile int32_t  niv_pico = 0;
static volatile uint64_t niv_suma2 = 0;
static volatile uint32_t niv_cuenta = 0;
static volatile uint8_t  niv_presente = 0;

#define NIV_RMS_MAX  96000u                /* 2 s a 48 kHz: 96000 × 2^46 < 2^64 */

#define DMA_STREAM   DMA2_Stream7
#define DMAMUX_CH    DMAMUX1_Channel15     /* DMA2 stream x ↔ canal 8 + x */

/* Trama que el DMA va a escribir ahora. NDTR cuenta palabras que faltan para
 * dar la vuelta; una trama son dos palabras. Si el DMA está a mitad de una
 * trama, esa trama todavía no cuenta (división entera hacia abajo). */
static uint32_t pos_dma(void)
{
  uint32_t faltan = DMA_STREAM->NDTR;
  uint32_t hechas = (BENCH_MIC_ANILLO * 2u) - faltan;   /* palabras escritas en esta vuelta */
  return (hechas / 2u) % BENCH_MIC_ANILLO;
}

void BenchMic_Init(void)
{
  /* 1. Reloj de núcleo del SPI1/2/3 = pll3_p (24,576 MHz), el mismo del SAI.
   *    D2CCIP1R.SPI123SEL = 010. Ningún otro periférico usa SPI1/2/3. */
  MODIFY_REG(RCC->D2CCIP1R, RCC_D2CCIP1R_SPI123SEL, RCC_D2CCIP1R_SPI123SEL_1);

  __HAL_RCC_GPIOB_CLK_ENABLE();
  __HAL_RCC_SPI2_CLK_ENABLE();
  __HAL_RCC_DMA2_CLK_ENABLE();

  /* 2. Patas: PB12 WS, PB13 CK, PB14 SDI, AF5. SDI sin pull: ya tiene 100 kΩ a GND. */
  GPIO_InitTypeDef gi = {0};
  gi.Pin       = BENCH_MIC_WS_PIN | BENCH_MIC_CK_PIN | BENCH_MIC_SD_PIN;
  gi.Mode      = GPIO_MODE_AF_PP;
  gi.Pull      = GPIO_NOPULL;
  gi.Speed     = GPIO_SPEED_FREQ_LOW;     /* 3 MHz: alcanza, y radia menos */
  gi.Alternate = BENCH_MIC_AF;
  HAL_GPIO_Init(BENCH_MIC_PORT, &gi);

  /* 3. DMA2_Stream7: periférico → memoria, 32/32 bits, circular, modo directo,
   *    prioridad baja, SIN interrupciones. */
  DMA_STREAM->CR &= ~DMA_SxCR_EN;
  while (DMA_STREAM->CR & DMA_SxCR_EN) { }
  DMA2->HIFCR = DMA_HIFCR_CTCIF7 | DMA_HIFCR_CHTIF7 | DMA_HIFCR_CTEIF7
              | DMA_HIFCR_CDMEIF7 | DMA_HIFCR_CFEIF7;
  DMA_STREAM->PAR  = (uint32_t)&SPI2->RXDR;
  DMA_STREAM->M0AR = (uint32_t)anillo;
  DMA_STREAM->NDTR = BENCH_MIC_ANILLO * 2u;
  DMA_STREAM->FCR  = 0;                                   /* directo: PSIZE = MSIZE */
  DMA_STREAM->CR   = (2u << DMA_SxCR_MSIZE_Pos)           /* 32 bits */
                   | (2u << DMA_SxCR_PSIZE_Pos)
                   | DMA_SxCR_MINC | DMA_SxCR_CIRC;       /* DIR = 00, PL = 00 (baja) */
  DMAMUX_CH->CCR   = DMA_REQUEST_SPI2_RX;
  DMA_STREAM->CR  |= DMA_SxCR_EN;

  /* 4. I2S2: maestro receptor (I2SCFG = 011), Philips (I2SSTD = 00), CKPOL = 0
   *    (el micrófono cambia SD en el flanco de bajada y se lee en el de subida),
   *    DATLEN = 32 bits, CHLEN = 32 bits, MCKOE = 0.
   *    Fws = 24,576 MHz / (64 × (2 × I2SDIV + ODD)) = 24,576 MHz / 512 = 48 kHz,
   *    SCK = 64 × 48 kHz = 3,072 MHz. */
  SPI2->CR1 = 0;
  SPI2->I2SCFGR = SPI_I2SCFGR_I2SMOD
                | (3u << SPI_I2SCFGR_I2SCFG_Pos)
                | (2u << SPI_I2SCFGR_DATLEN_Pos)
                | SPI_I2SCFGR_CHLEN
                | (4u << SPI_I2SCFGR_I2SDIV_Pos);
  SPI2->CFG1 = SPI_CFG1_RXDMAEN;      /* FTHLV = 0: un pedido de DMA por palabra */
  SPI2->CFG2 = SPI_CFG2_AFCNTR;       /* las patas siguen siendo del I2S con SPE = 0 */
  SPI2->IFCR = 0xFFFFFFFFu;
  SPI2->CR1 |= SPI_CR1_SPE;
  SPI2->CR1 |= SPI_CR1_CSTART;        /* maestro: empieza a generar SCK y WS */

  mic_sync_init(&sinc, BENCH_MIC_ANILLO);
}

uint32_t BenchMic_MitadAdc(uint32_t n, uint32_t atraso_adc)
{
  uint32_t ini = mic_sync_paso(&sinc, pos_dma(), n, atraso_adc);

  /* Un desborde del I2S (el DMA no llegó a leer) se cuenta y se limpia. Puede
   * correr las ranuras una palabra: por eso la ranura se re-detecta siempre. */
  if (SPI2->SR & SPI_SR_OVR) {
    SPI2->IFCR = SPI_IFCR_OVRC;
    desbordes++;
  }

  /* ¿Qué ranura trae el micrófono? La que tiene algo distinto de cero mientras
   * la otra está toda en cero. Con las dos en cero (sin micrófono) no se decide. */
  uint32_t nz0 = 0, nz1 = 0;
  for (uint32_t i = 0; i < n; i++) {
    uint32_t t = ((ini + i) % BENCH_MIC_ANILLO) * 2u;
    nz0 += (anillo[t] != 0);
    nz1 += (anillo[t + 1u] != 0);
  }
  if (nz0 && !nz1) ranura = 0;
  else if (nz1 && !nz0) ranura = 1;

  if (ranura <= 1u) {
    int32_t  pk = niv_pico;
    uint64_t s2 = 0;
    for (uint32_t i = 0; i < n; i++) {
      int32_t v = anillo[((ini + i) % BENCH_MIC_ANILLO) * 2u + ranura] >> 8;
      int32_t a = (v < 0) ? -v : v;
      if (a > pk) pk = a;
      s2 += (uint64_t)((int64_t)v * v);
    }
    niv_pico = pk;
    /* El RMS se toma sobre los primeros NIV_RMS_MAX tramas después de cada
     * lectura: con más, la suma de cuadrados a fondo de escala desborda los
     * 64 bits (2^46 por muestra). El pico sí ve todo el período. */
    if (niv_cuenta < NIV_RMS_MAX) { niv_suma2 += s2; niv_cuenta += n; }
    niv_presente = 1;
  }
  return ini;
}

int32_t BenchMic_Muestra(uint32_t trama)
{
  if (ranura > 1u) return 0;
  return anillo[(trama % BENCH_MIC_ANILLO) * 2u + ranura] >> 8;   /* 24 bits con signo */
}

/* Raíz cuadrada entera (nano.specs: nada de float en los mensajes). */
static uint32_t raiz(uint64_t x)
{
  uint64_t r = 0, b = (uint64_t)1 << 62;
  while (b > x) b >>= 2;
  while (b) {
    if (x >= r + b) { x -= r + b; r = (r >> 1) + b; }
    else r >>= 1;
    b >>= 2;
  }
  return (uint32_t)r;
}

void BenchMic_Nivel(int32_t *pico, int32_t *rms, uint8_t *presente)
{
  __disable_irq();
  int32_t  pk = niv_pico;
  uint64_t s2 = niv_suma2;
  uint32_t c  = niv_cuenta;
  uint8_t  pr = niv_presente;
  niv_pico = 0; niv_suma2 = 0; niv_cuenta = 0; niv_presente = 0;
  __enable_irq();
  *pico = pk;
  *rms = c ? (int32_t)raiz(s2 / c) : 0;
  *presente = pr;
}

uint8_t  BenchMic_Ranura(void)      { return ranura; }
uint16_t BenchMic_Reenganches(void) { return sinc.reenganches; }
uint32_t BenchMic_Desbordes(void)   { return desbordes; }

#endif /* BOARD_HAS_BENCH_MIC */
