# IP-Level MAS — `apb_spi_master_8` (APB3 SPI Mode-0 Master Controller)

| Attribute | Value |
|---|---|
| Document ID | `MAS-IP-001` |
| Hierarchy Level | IP (Multi-Sub-Block) |
| Top Module | `apb_spi_master_8` |
| Protocols | APB3 Slave + SPI Mode-0 Master (`CPOL=0`, `CPHA=0`) |
| Clock Domains | 1 (`pclk`) |
| Reset Policy | Synchronous active-low (`presetn`) |
| Decomposition | 3 leaf sub-blocks + top wrapper |

---

## 1. Overview & Architecture

`apb_spi_master_8` is a software-controlled, full-duplex, 8-bit MSB-first SPI Mode-0 master peripheral behind a 32-bit APB3 slave interface.

### Sub-Block Decomposition
```
               +------------------------------------------------+
               |               apb_spi_master_8                 |
               |                                                |
  APB3 Bus --->|  +--------------+   +-------------+            |
               |  | apb_csr_bank |-->| spi_clk_div |---+        |
               |  +--------------+   +-------------+   | sclk_en|
               |         | tx_byte,                    v        |
  irq_out <----|         | start,    +----------------+         |---> sclk
               |         | cs_force  | spi_shift_core |-------->|---> cs_n
               |         +<----------| rx_byte, busy, |-------->|---> mosi
               |                     | done, rx_valid |<--------|---- miso
               |                     +----------------+         |
               +------------------------------------------------+
```

| Sub-block | Responsibility |
|---|---|
| `apb_csr_bank` | APB3 decode, RW/RO/W1P/W1C registers, `pslverr`, `irq_out` |
| `spi_clk_div` | Even clock divider producing single-cycle `sclk_tick` pulses |
| `spi_shift_core` | Mode-0 FSM, `sclk`/`cs_n`/`mosi` generation, `miso` sampling |

---

## 2. External Interface

| Port | Dir | Width | Reset Value | Description |
|---|---|---:|---|---|
| `pclk` | input | 1 | — | Peripheral clock |
| `presetn` | input | 1 | — | Synchronous active-low reset |
| `psel` | input | 1 | — | APB select |
| `penable` | input | 1 | — | APB access phase enable |
| `pwrite` | input | 1 | — | `1`=write, `0`=read |
| `paddr` | input | 8 | — | Byte offset (word-aligned) |
| `pwdata` | input | 32 | — | Write data |
| `prdata` | output | 32 | `32'd0` | Read data |
| `pready` | output | 1 | `1'b1` | Always-ready single-cycle slave |
| `pslverr` | output | 1 | `1'b0` | Asserted on unmapped offset access |
| `sclk` | output | 1 | `1'b0` | SPI clock (idles LOW in Mode 0) |
| `cs_n` | output | 1 | `1'b1` | Active-low chip select |
| `mosi` | output | 1 | `1'b0` | Master Out Slave In |
| `miso` | input | 1 | — | Master In Slave Out |
| `irq_out` | output | 1 | `1'b0` | Interrupt (`STATUS.done && CTRL.irq_en`) |

---

## 3. Register Map

Base offset relative to `paddr[7:0]`. Unmapped offsets return `prdata = 32'd0` and `pslverr = 1'b1`.

| Offset | Name | Access | Reset | Bitfield Specification |
|---|---|---|---|---|
| `0x00` | `CTRL` | RW | `32'h0000_0000` | `[0] start` (W1P: self-clearing start pulse; ignored if `busy=1`); `[1] cs_force_low` (holds `cs_n=0` across frames); `[2] irq_en` (enables `irq_out`); `[31:3]` reserved (`0`) |
| `0x04` | `STATUS` | RO/W1C | `32'h0000_0000` | `[0] busy` (RO: `1` during active frame); `[1] done` (W1C: latched on frame completion); `[2] rx_valid` (RO: set on completion, cleared on `RXDATA` read); `[31:3]` reserved (`0`) |
| `0x08` | `TXDATA` | RW | `32'h0000_0000` | `[7:0] tx_byte` (MSB shifted first); `[31:8]` reserved (`0`) |
| `0x0C` | `RXDATA` | RO | `32'h0000_0000` | `[7:0] rx_byte` (last captured frame; reading clears `STATUS.rx_valid`); `[31:8]` reserved (`0`) |
| `0x10` | `CLKDIV` | RW | `32'h0000_0004` | `[15:0] half_period` (number of `pclk` cycles per half `sclk`; `0` clamped to `1`); `[31:16]` reserved (`0`) |

---

## 4. `spi_shift_core` FSM & Timing (Mode 0)

### Mode-0 Rules (`CPOL=0`, `CPHA=0`)
- Idle: `sclk = 0`, `cs_n = ~cs_force_low`.
- First bit (`tx_byte[7]`) is driven onto `mosi` **before** the first rising edge of `sclk`.
- `miso` is sampled on each **rising edge** of `sclk` (8 samples total).
- `mosi` shifts to the next bit on each **falling edge** of `sclk`.

### States
| State | Entry Action | Transition |
|---|---|---|
| `ST_IDLE` | `sclk=0`, `busy=0`, `cs_n=~cs_force_low` | On `start && !busy`: load `tx_shreg <= tx_byte`, `mosi <= tx_byte[7]`, `bit_cnt <= 3'd7`, `cs_n <= 0`, `busy <= 1` → `ST_ASSERT_CS` |
| `ST_ASSERT_CS` | Hold `cs_n=0`, `sclk=0` for 1 half-period | On `sclk_tick`: `sclk <= 1`, sample `miso` → `ST_SHIFT_HIGH` |
| `ST_SHIFT_HIGH` | `sclk=1` | On `sclk_tick`: `sclk <= 0`; if `bit_cnt == 0` → `ST_DONE`; else decrement `bit_cnt`, drive next `mosi` → `ST_SHIFT_LOW` |
| `ST_SHIFT_LOW` | `sclk=0` | On `sclk_tick`: `sclk <= 1`, sample `miso` → `ST_SHIFT_HIGH` |
| `ST_DONE` | Latch `rx_byte`, pulse `done_tick`, `busy <= 0`, `cs_n <= ~cs_force_low` | Next cycle → `ST_IDLE` |

### Frame Duration
With `half_period = H` (clamped `>= 1`), one 8-bit frame takes approximately `17 * H` `pclk` cycles from `start` to `done_tick`.

---

## 5. Corner Cases & Error Handling

1. Writing `CTRL.start=1` while `STATUS.busy=1` must **not** restart or corrupt the in-flight frame.
2. Writing `CLKDIV=0` must be treated as `1` (prevents divide-by-zero / stalled FSM).
3. Reading `RXDATA` clears `STATUS.rx_valid` on the exact APB access cycle (`psel && penable && !pwrite && paddr==8'h0C`).
4. APB writes to `STATUS` with `pwdata[1]=1` clear `done`; writing `pwdata[1]=0` leaves `done` unchanged (true W1C).
5. Unmapped offset read/write asserts `pslverr=1` and never stalls `pready`.

---

## 6. Formal / SVA Invariants

1. `(!busy && !cs_force_low) |-> cs_n` (CS deasserted when idle unless forced)
2. `(!busy) |-> !sclk` (Mode-0 clock idles low)
3. `irq_out == (status_done && ctrl_irq_en)` (exact combinational/registered interrupt gate)
4. `(psel && penable && (paddr > 8'h10)) |-> (pready && pslverr)` (unmapped trap)
5. `($rose(busy)) |-> (cs_n == 1'b0)`

---

## 7. Verification Plan & Exit Criteria

| ID | Scenario | Check |
|---|---|---|
| `IP-T1` | Register reset & RW/RO/W1C sweep | Exact reset & mask behavior |
| `IP-T2` | Full-duplex loopback (`mosi -> miso`) for `0xA5`, `0x3C`, `0x00`, `0xFF` | `RXDATA == TXDATA` |
| `IP-T3` | `start` asserted while `busy=1` | Ignored; first frame completes intact |
| `IP-T4` | `CLKDIV=0`, `1`, `8` edge-spacing check | Half-period matches `max(1, CLKDIV)` |
| `IP-T5` | `irq_en=0` vs `irq_en=1` + W1C clear | `irq_out` asserts and clears properly |
| `IP-T6` | Unmapped APB access | `pready=1`, `pslverr=1` |
| `IP-T7` | Mutation + Verilator `-Wall` | 0 lint errors, `kill_rate >= 0.70` |
