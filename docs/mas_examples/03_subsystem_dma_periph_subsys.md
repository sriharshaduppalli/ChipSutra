# Subsystem-Level MAS — `dma_periph_subsys` (Dual-Clock Stream DMA Subsystem)

| Attribute | Value |
|---|---|
| Document ID | `MAS-SUB-001` |
| Hierarchy Level | Subsystem (Multi-Clock) |
| Top Module | `dma_periph_subsys` |
| Protocols | APB3 Slave (`pclk`) + AXI4-Stream In/Out (`dclk`) |
| Clock Domains | 2 asynchronous (`pclk`, `dclk`) |
| Reset Policy | Synchronous active-low per domain (`presetn`, `drst_n`) |
| Decomposition | 5 leaf sub-blocks + top wrapper |

---

## 1. Overview & Architecture

`dma_periph_subsys` bridges a low-frequency control plane (`pclk`) to a high-speed 32-bit streaming data plane (`dclk`). Software configures transfer length and triggers the DMA through APB3 CSRs; all cross-domain signals traverse explicit CDC primitives.

### Block Diagram
```
    pclk / presetn domain        |  CDC Boundary  |       dclk / drst_n domain
                                 |                |
 APB3 -> +-------------+  start  | cdc_pulse_     |   +-------------------+
         | apb_dma_csr |---------+ toggle (p->d)  +-->|                   |
 irq <---+(done, busy, |         |                |   | dma_simple_stream |<-- s_axis
         | beat, pkt)  |<--------+ cdc_pulse_     +<--+ (len_beats, last) |--> m_axis
         +-------------+  done   | toggle (d->p)  |   +-------------------+
               ^                 |                |             |
               | busy            | cdc_sync_2ff   |             v
               +-----------------+ (d->p)         |<---+--------+--------+
                                 |                |    | fifo_async_gray |
                                 |                |    | _16x32          |
                                 |                |    +-----------------+
                                 |                |             |
                                 |                |    +------------------+
                                 |                |    | axis_pkt_counter |
                                 |                |    +------------------+
```

### Sub-Block List
| Sub-block | Domain | Responsibility |
|---|---|---|
| `apb_dma_csr` | `pclk` | Control/status registers, `irq_out`, `pslverr` |
| `cdc_pulse_toggle` (×2) | `pclk↔dclk` | Single-cycle pulse crossing for `start` and `done` |
| `cdc_sync_2ff` | `dclk→pclk` | 2-FF synchronizer for `busy` status level |
| `fifo_async_gray_16x32` | `pclk↔dclk` | Gray-coded 16 × 32-bit async FIFO for data decoupling |
| `dma_simple_stream` | `dclk` | Beat counter, `m_tlast` insertion on final beat, `done` pulse |
| `axis_pkt_counter` | `dclk` | Passive monitor counting accepted beats and `tlast` packets |

---

## 2. External Interface

| Port | Dir | Width | Domain | Description |
|---|---|---:|---|---|
| `pclk` | input | 1 | `pclk` | Control plane clock |
| `presetn` | input | 1 | `pclk` | Sync active-low reset for `pclk` domain |
| `psel`, `penable`, `pwrite` | input | 1 | `pclk` | APB3 control |
| `paddr` | input | 8 | `pclk` | APB3 register offset |
| `pwdata` / `prdata` | in / out | 32 | `pclk` | APB3 data buses |
| `pready` / `pslverr` | output | 1 | `pclk` | APB3 completion / error |
| `irq_out` | output | 1 | `pclk` | `STATUS.done && CTRL.irq_en` |
| `dclk` | input | 1 | `dclk` | Data plane clock |
| `drst_n` | input | 1 | `dclk` | Sync active-low reset for `dclk` domain |
| `s_tvalid`, `s_tready`, `s_tdata[31:0]` | in/out/in | — | `dclk` | Source AXI4-Stream |
| `m_tvalid`, `m_tready`, `m_tdata[31:0]`, `m_tlast` | out/in/out/out | — | `dclk` | Destination AXI4-Stream |

---

## 3. Register Map (`pclk` domain)

| Offset | Name | Access | Reset | Fields |
|---|---|---|---|---|
| `0x00` | `CTRL` | RW | `32'h0` | `[0] start` (W1P, ignored if `busy=1`); `[1] irq_en`; `[2] clear_cnt` (W1P) |
| `0x04` | `LEN_BEATS` | RW | `32'h0` | `[15:0] len_beats` (number of 32-bit beats per transfer) |
| `0x08` | `STATUS` | RO/W1C | `32'h0` | `[0] busy` (RO, synced from `dclk`); `[1] done` (W1C, latched from `done` toggle) |
| `0x0C` | `BEAT_CNT` | RO | `32'h0` | `[31:0]` cumulative accepted output beats (`m_tvalid && m_tready`) |
| `0x10` | `PKT_CNT` | RO | `32'h0` | `[31:0]` cumulative accepted output packets (`m_tvalid && m_tready && m_tlast`) |

---

## 4. Operational Sequence

1. Software writes `LEN_BEATS = N` (`N >= 1`) and `CTRL.irq_en = 1`.
2. Software writes `CTRL.start = 1` (single-cycle pulse in `pclk`).
3. `cdc_pulse_toggle` crosses `start` into `dclk`.
4. `dma_simple_stream` latches `len_beats`, asserts `busy = 1`, and forwards `N` accepted beats (`s_fire -> m_fire`).
5. On beat index `N - 1`, `dma_simple_stream` asserts `m_tlast = 1`.
6. After the final beat handshake completes, `dma_simple_stream` deasserts `busy`, pulses `done` for 1 `dclk` cycle.
7. `cdc_pulse_toggle` returns `done` to `pclk`, latching sticky `STATUS.done = 1` and asserting `irq_out`.
8. Software clears `STATUS.done` via W1C (`pwdata[1] = 1`).

### Zero-Length Transfer Guard (`LEN_BEATS == 0`)
When `start` arrives with `len_beats == 0`, `dma_simple_stream` must **not** transfer any beat or underflow the beat counter; it immediately pulses `done` cleanly and returns to idle.

---

## 5. CDC Rules (Strict)

1. **No combinational crossing:** Every signal crossing `pclk ↔ dclk` passes through `cdc_pulse_toggle`, `cdc_sync_2ff`, or `fifo_async_gray_16x32`.
2. **Gray pointers only:** FIFO pointers change by at most 1 bit per increment before crossing domains.
3. **No multi-bit unsynchronized buses:** `LEN_BEATS` is treated as quasi-static (written by SW before `start` and held constant while `busy == 1`).
4. **Independent resets:** `presetn` resets `pclk` flops; `drst_n` resets `dclk` flops.

---

## 6. Formal / SVA Invariants

1. `m_tlast` asserts strictly on the `len_beats`-th accepted beat (`beat_idx == len_beats - 1`).
2. `irq_out == (status_done && ctrl_irq_en)`.
3. `(m_tvalid && !m_tready) |=> (m_tvalid && $stable(m_tdata) && $stable(m_tlast))`.
4. `BEAT_CNT` increments by 1 if and only if `m_tvalid && m_tready` (excluding `clear_cnt`).
5. Unmapped APB offsets return `pready = 1` and `pslverr = 1`.

---

## 7. Verification Plan & Exit Criteria

| ID | Scenario | Check |
|---|---|---|
| `SUB-T1` | `pclk:dclk = 1:3` transfer of 16 beats | Exact payload + `m_tlast` on beat 15 + `done` IRQ |
| `SUB-T2` | `pclk:dclk = 3:2` transfer of 32 beats with random `m_tready` | Zero drop/dup, `BEAT_CNT==32`, `PKT_CNT==1` |
| `SUB-T3` | Zero-length transfer (`LEN_BEATS=0`) | Immediate `done`, zero output beats |
| `SUB-T4` | Back-to-back transfers + W1C clear | Clean status/IRQ re-arm |
| `SUB-T5` | Start while `busy=1` | Ignored without corrupting active burst |
| `SUB-T6` | Verilator `-Wall` + mutation | 0 lint errors, `kill_rate >= 0.60` |
