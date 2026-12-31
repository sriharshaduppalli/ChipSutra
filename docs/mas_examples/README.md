# ChipSutra Reference MAS Library

Detailed Micro-Architecture Specifications (MAS) spanning four design hierarchy levels. Each document is structured so it can be used both as an engineering design reference and as direct input to ChipSutra's bounded agentic pipeline (`parse_spec -> decompose -> spec2rtl -> spec2tb -> simulate -> debug -> mutate -> formal -> verdict`).

| Level | File | Top Module | Clocks | Decomposition | Primary Focus |
|---|---|---|---|---|---|
| Block | [01_block_axis_skid_buf_32.md](01_block_axis_skid_buf_32.md) | `axis_skid_buf_32` | 1 (`clk`) | Monolithic leaf | Registered `tready` cut, 2-entry elastic storage, zero bubbles |
| IP | [02_ip_apb_spi_master_8.md](02_ip_apb_spi_master_8.md) | `apb_spi_master_8` | 1 (`pclk`) | 3 sub-blocks | APB3 CSR bank, clock divider, SPI Mode-0 full-duplex FSM |
| Subsystem | [03_subsystem_dma_periph_subsys.md](03_subsystem_dma_periph_subsys.md) | `dma_periph_subsys` | 2 (`pclk`, `dclk`) | 5 sub-blocks | Dual-clock CDC (Gray FIFO + toggle sync), stream DMA, monitoring |
| SoC | [04_soc_mini_periph_soc_top.md](04_soc_mini_periph_soc_top.md) | `mini_periph_soc_top` | 2 (`sys_clk`, `io_clk`) | 7+ blocks | Address map, reset tree, APB decode, IRQ matrix, watchdog recovery |

## Using These Specs in ChipSutra

- **Direct RTL/TB run:** Pass the file contents as `spec_text` to `POST /api/agent/run` (or `run_agentic_pipeline(...)`).
- **Verification bars (`AgentGoal`):**
  - Block / IP: `target_verdict="verified_oss"`, `min_mutation_kill_rate=0.70`, `require_formal_pass=True`
  - Subsystem: `target_verdict="verified_oss"`, `min_mutation_kill_rate=0.60`, `require_vplan_closed=True`
  - SoC: `target_verdict="sim_pass"` for initial integration smoke, then promote leaf/subsystem blocks independently.
- **Coding conventions across all 4 MAS specs:**
  - Synthesizable IEEE 1800 SystemVerilog only.
  - No `1'bz` tristates, no delays (`#`), no `TODO` placeholders.
  - Explicit `logic` declarations for all internal interconnect wires.
  - Verilator `--lint-only -Wall` clean target.
