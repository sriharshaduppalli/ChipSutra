# Block-Level MAS — `axis_skid_buf_32` (AXI4-Stream Elastic Skid Buffer)

| Attribute | Value |
|---|---|
| Document ID | `MAS-BLK-001` |
| Hierarchy Level | Block (Leaf) |
| Top Module | `axis_skid_buf_32` |
| Protocol | AXI4-Stream (32-bit data + `tlast`) |
| Clock Domains | 1 (`clk`) |
| Reset Policy | Synchronous active-low (`rst_n`) |
| Target Toolchain | Verilator `--lint-only -Wall` + simulation + SVA |

---

## 1. Overview & Goals

`axis_skid_buf_32` inserts a full-throughput, zero-bubble pipeline cut on an AXI4-Stream channel so downstream `m_tready` backpressure never feeds combinationally back to upstream `s_tready`.

### Key Design Goals
- Peak throughput of **1 beat/cycle** with zero bubbles when downstream is ready.
- **Zero combinational path** from `m_tready` to `s_tready` (prevents long timing arcs and combinational loops across hierarchy boundaries).
- **2-entry elastic storage** (`out_*` main stage + `skid_*` overflow stage).
- Lossless, order-preserving transfer of `tdata[31:0]` and `tlast`.

### Non-Goals
- Data width conversion, clock domain crossing, or packet buffering beyond 2 beats.

---

## 2. External Interface

| Port | Dir | Width | Clock | Reset Value | Description |
|---|---|---:|---|---|---|
| `clk` | input | 1 | — | — | Rising-edge system clock |
| `rst_n` | input | 1 | `clk` | — | Synchronous active-low reset |
| `s_tvalid` | input | 1 | `clk` | — | Upstream beat valid |
| `s_tready` | output | 1 | `clk` | `1'b1` | Upstream ready (`~skid_valid`) |
| `s_tdata` | input | 32 | `clk` | — | Upstream payload word |
| `s_tlast` | input | 1 | `clk` | — | Upstream end-of-packet marker |
| `m_tvalid` | output | 1 | `clk` | `1'b0` | Downstream beat valid (`out_valid`) |
| `m_tready` | input | 1 | `clk` | — | Downstream ready |
| `m_tdata` | output | 32 | `clk` | `32'd0` | Downstream payload word (`out_data`) |
| `m_tlast` | output | 1 | `clk` | `1'b0` | Downstream end-of-packet marker (`out_last`) |

### Handshake Equations
- `s_fire = s_tvalid && s_tready`
- `m_fire = m_tvalid && m_tready`

---

## 3. Micro-Architecture

```
                 +----------------------+
  s_tdata/last ->|                      |---> m_tdata/last
  s_tvalid ----->|   axis_skid_buf_32   |---> m_tvalid (out_valid)
  s_tready <-----|  [skid]  -->  [out]  |<--- m_tready
                 +----------------------+
```

### Internal State Registers
| Register | Width | Reset | Purpose |
|---|---:|---|---|
| `out_valid` | 1 | `1'b0` | Main output register occupied |
| `out_data` | 32 | `32'd0` | Main output payload |
| `out_last` | 1 | `1'b0` | Main output `tlast` |
| `skid_valid` | 1 | `1'b0` | Skid register occupied |
| `skid_data` | 32 | `32'd0` | Overflow payload captured during stall |
| `skid_last` | 1 | `1'b0` | Overflow `tlast` captured during stall |

### Output Assignments
- `s_tready = ~skid_valid` (purely registered source — **no dependence on `m_tready`**)
- `m_tvalid = out_valid`
- `m_tdata  = out_data`
- `m_tlast  = out_last`

### Next-State Truth Table (on `posedge clk`)

| State (`out_valid`, `skid_valid`) | `m_tready` | `s_tvalid` | Action | Next (`out_valid`, `skid_valid`) |
|---|---|---|---|---|
| `(0, 0)` Empty | x | 0 | Hold idle | `(0, 0)` |
| `(0, 0)` Empty | x | 1 | Load `out <= s` | `(1, 0)` |
| `(1, 0)` Full | 1 | 0 | Drain `out` | `(0, 0)` |
| `(1, 0)` Full | 1 | 1 | Stream-through `out <= s` | `(1, 0)` |
| `(1, 0)` Full | 0 | 0 | Hold `out` | `(1, 0)` |
| `(1, 0)` Full | 0 | 1 | Capture `skid <= s` | `(1, 1)` |
| `(1, 1)` Skid full | 0 | x | Hold both (`s_tready=0`) | `(1, 1)` |
| `(1, 1)` Skid full | 1 | x | Move `out <= skid`, clear `skid_valid` | `(1, 0)` |

*Illegal state:* `(0, 1)` must be unreachable after reset. If ever reached due to fault injection, next cycle should self-recover by moving `skid` into `out`.

---

## 4. Latency, Throughput & Corner Cases

- **Zero-load latency:** 1 clock cycle (`s_fire` on cycle `T` → `m_tvalid` high on cycle `T+1`).
- **Sustained throughput:** 1 beat/cycle when `m_tready=1`.
- **Stall absorption:** Accepts 1 additional beat on the cycle `m_tready` drops, then deasserts `s_tready` on the following cycle.
- **Corner cases:**
  1. `rst_n` asserted mid-burst while both `out` and `skid` are occupied → outputs immediately clear on next `posedge clk`.
  2. `m_tready` toggling every cycle (`1,0,1,0,...`) with continuous `s_tvalid=1` → zero dropped/duplicated beats.
  3. Back-to-back single-beat packets (`tlast=1` every beat).
  4. `s_tvalid` asserts on the same cycle `s_tready` falls → beat must NOT be accepted.

---

## 5. Formal / SVA Invariants

1. **Reset state:** `(!rst_n) |=> (!m_tvalid && s_tready)`
2. **AXI4-Stream stability:** `(m_tvalid && !m_tready) |=> (m_tvalid && $stable(m_tdata) && $stable(m_tlast))`
3. **No unreachable skid-only state:** `!(skid_valid && !out_valid)`
4. **Conservation:** With a reference FIFO scoreboard, `accepted_count == emitted_count + out_valid + skid_valid`.
5. **Backpressure isolation:** Structural check that `s_tready` is a single-bit negation of register `skid_valid`.

---

## 6. Verification Plan & Exit Criteria

| ID | Test Scenario | Check | Goal |
|---|---|---|---|
| `BLK-T1` | Reset during idle and mid-transfer | `m_tvalid == 0`, `s_tready == 1` | Pass |
| `BLK-T2` | Continuous burst (64 beats, `m_tready=1`) | Exact order & `tlast`, 1 beat/cycle | Pass |
| `BLK-T3` | Alternating `m_tready` (`1,0,1,0`) | Zero loss/duplication | Pass |
| `BLK-T4` | Random `s_tvalid`/`m_tready` (500 cycles, 3 seeds) | Scoreboard match + stability SVA | Pass |
| `BLK-T5` | Mutation testing | Kill off-by-one, dropped `tlast`, stuck `s_tready` | `kill_rate >= 0.70` |
| `BLK-T6` | Verilator `-Wall` + formal SVA | 0 errors | Pass |
