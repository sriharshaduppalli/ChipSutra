# SoC-Level MAS — `mini_periph_soc_top` (Lightweight Sensor / Control SoC)

| Attribute | Value |
|---|---|
| Document ID | `MAS-SOC-001` |
| Hierarchy Level | SoC Top |
| Top Module | `mini_periph_soc_top` |
| Fabric | 32-bit APB3 Interconnect (`apb_mux_8slave` / default trap slave) |
| Clock Domains | 2 (`sys_clk`, `io_clk`) |
| Reset Policy | Async assert, sync deassert per domain via `cdc_reset_sync` + watchdog reset |
| Target | Integration verification, address-map sweep, end-to-end smoke flows |

---

## 1. Overview & Architecture

`mini_periph_soc_top` integrates a scratchpad SRAM, standard control peripherals (GPIO, IRQ controller, watchdog), SPI master, PWM actuator, and a dual-clock stream DMA subsystem behind a unified 32-bit APB3 fabric.

### Top-Level Block Diagram
```
  ext_rst_n ----+
                v
  wdt_rst_n ->[AND]-> cdc_reset_sync(sys_clk) -> sys_rst_n
                  \-> cdc_reset_sync(io_clk)  -> io_rst_n

                       +--------------------------------+
  Host APB3 Master --->|  apb_addr_decode / mux (8-way) |
                       +--------------------------------+
                         |    |    |    |    |    |    |
      +------------------+    |    |    |    |    |    +------------------+
      v                       v    v    v    v    v                       v
  sp_ram_sync             gpio   irq   wdt  spi  pwm               dma_periph_subsys
   1024x32               ctrl_8 ctrl_8 32  mstr_8 gen              (sys_clk / io_clk)
      |                     |     ^    |     |     |                  |         ^
      |                 gpio_io   |  wdt_rst SPI  pwm_out          m_axis    s_axis
      |                           |
      +-----(irq[3:0] aggregated into irq_ctrl_8 -> irq_out)
```

---

## 2. Clock & Reset Architecture

| Signal | Source | Domain | Sync Method | Consumers |
|---|---|---|---|---|
| `sys_clk` | External pin | `sys_clk` | — | APB fabric, SRAM, GPIO, IRQ, WDT, SPI, PWM, DMA CSR |
| `io_clk` | External pin | `io_clk` | — | DMA data plane (`dma_simple_stream`, async FIFO read/write side, `axis_pkt_counter`) |
| `ext_rst_n` | External pin | Async | `cdc_reset_sync` | Both domains |
| `wdt_rst_n` | `watchdog_timer32` | `sys_clk` | Combined with `ext_rst_n` | Resets `sys_clk` and `io_clk` domains on expiration |

### Reset Rule
- **Assertion:** Asynchronous (`!ext_rst_n || !wdt_rst_n`).
- **Deassertion:** Synchronized through 2-FF `cdc_reset_sync` in each domain so all flops exit reset cleanly on their own clock edge.

---

## 3. Global Address Map (32-bit Byte Address)

Decoded from `paddr[31:0]`. Sub-block offsets use the lower bits (`paddr[11:0]` for SRAM, `paddr[7:0]` for peripherals).

| Base Address | End Address | Size | Slot | Module | Function |
|---|---|---|---|---|---|
| `0x0000_0000` | `0x0000_0FFF` | 4 KB | `S0` | `sp_ram_sync_1024x32` | Single-cycle scratchpad SRAM |
| `0x1000_0000` | `0x1000_00FF` | 256 B | `S1` | `gpio_ctrl_8` | 8-bit GPIO (`DIR`, `OUT`, `IN`, edge IRQ) |
| `0x1000_1000` | `0x1000_10FF` | 256 B | `S2` | `irq_ctrl_8` | 8-input IRQ mask/enable/W1C pending |
| `0x1000_2000` | `0x1000_20FF` | 256 B | `S3` | `watchdog_timer32` | 32-bit countdown timer (`LOAD`, `CTRL`, `KICK`) |
| `0x1000_3000` | `0x1000_30FF` | 256 B | `S4` | `apb_spi_master_8` | SPI Mode-0 master ([MAS-IP-001](02_ip_apb_spi_master_8.md)) |
| `0x1000_4000` | `0x1000_40FF` | 256 B | `S5` | `apb_pwm_gen` | 8-bit PWM generator (`PERIOD`, `DUTY`, `EN`) |
| `0x2000_0000` | `0x2000_00FF` | 256 B | `S6` | `dma_periph_subsys` | Dual-clock DMA ([MAS-SUB-001](03_subsystem_dma_periph_subsys.md)) |
| All other | — | — | `DEF` | Default trap slave | `pready=1`, `pslverr=1`, `prdata=32'hDEAD_BEEF` |

### Address Decode Invariant
- `psel_s[6:0]` must be **one-hot or zero** at all times (`$onehot0(psel_s)`).
- Every APB transaction terminates with `pready == 1` (no hung bus on unmapped addresses).

---

## 4. Interrupt Aggregation Matrix (`irq_ctrl_8`)

| Bit | Source Module | Event | Polarity | Clear Method |
|---:|---|---|---|---|
| `irq[0]` | `dma_periph_subsys` | Transfer `done` | Active-high | W1C at DMA + IRQ controller |
| `irq[1]` | `apb_spi_master_8` | Frame `done` | Active-high | W1C at SPI + IRQ controller |
| `irq[2]` | `gpio_ctrl_8` | Input edge detect | Active-high | W1C at IRQ controller |
| `irq[3]` | `watchdog_timer32` | Pre-reset warning | Active-high | Kick WDT or W1C |
| `irq[7:4]` | Reserved | Tied `1'b0` | — | — |

`irq_out = |(pending & mask & enable)`.

---

## 5. External Top-Level Ports

- **Clocks & Reset:** `sys_clk`, `io_clk`, `ext_rst_n`
- **Host APB3 Slave:** `psel`, `penable`, `pwrite`, `paddr[31:0]`, `pwdata[31:0]`, `prdata[31:0]`, `pready`, `pslverr`
- **GPIO:** `gpio_in[7:0]`, `gpio_out[7:0]`, `gpio_oe[7:0]` (no internal `1'bz` tristates — pad ring owns IO buffer)
- **SPI:** `spi_sclk`, `spi_cs_n`, `spi_mosi`, `spi_miso`
- **PWM:** `pwm_out`
- **Stream DMA:** `dma_s_tvalid`, `dma_s_tready`, `dma_s_tdata[31:0]`, `dma_m_tvalid`, `dma_m_tready`, `dma_m_tdata[31:0]`, `dma_m_tlast`
- **Status:** `irq_out`, `wdt_reset_active`

---

## 6. Key SoC Scenarios

### Scenario A — Reset & Boot Bring-Up
1. Assert `ext_rst_n = 0` for >= 4 cycles of both `sys_clk` and `io_clk`.
2. Release `ext_rst_n = 1`; confirm `sys_rst_n` and `io_rst_n` release synchronously.
3. Verify `irq_out = 0`, `spi_cs_n = 1`, `spi_sclk = 0`, `gpio_oe = 0`, `pwm_out = 0`.

### Scenario B — Unmapped Address Trap
1. Read `0x3000_0000` and `0x1000_5000`.
2. Verify `pready = 1`, `pslverr = 1`, `prdata = 32'hDEAD_BEEF`, and no peripheral state changes.

### Scenario C — End-to-End Peripheral Smoke
1. Write/read back `sp_ram_sync_1024x32` at `0x0000_0000` and `0x0000_0FFC`.
2. Configure `gpio_ctrl_8` outputs (`DIR=0xFF`, `OUT=0x5A`).
3. Configure `apb_spi_master_8` loopback and confirm `irq[1]` fires and clears via W1C.
4. Trigger 8-beat `dma_periph_subsys` transfer across asynchronous `sys_clk`/`io_clk`, confirm `irq[0]` fires and `BEAT_CNT == 8`.
5. Enable `watchdog_timer32` with short `LOAD` (e.g., `16`), confirm kick prevents reset, then stop kicking and confirm `wdt_rst_n` resets the SoC cleanly.

---

## 7. Integration & Sign-Off Rules

1. Zero implicit wires — every interconnect signal declared explicitly as `logic`.
2. Zero `1'bz` tristates inside the core (`gpio_oe` drives external pad ring).
3. Every sub-block compiles cleanly under Verilator `--lint-only -Wall` standalone before top integration.
4. Top-level verification closes all rows of the address-map decode sweep, IRQ aggregation matrix, and Scenario A–C smoke tests.
