"""Port-name aliases per protocol role, shared by the bench goldens and the
auto-formal contracts so both recognise the same DUT."""
from __future__ import annotations

UART_TX_LINE = ("tx", "txd", "uart_tx", "uart_txd", "tx_out", "txd_out", "tx_o", "txd_o", "serial_out")
UART_TX_DATA = ("din", "tx_data", "data", "data_in", "tx_din", "tx_byte_in")
UART_TX_START = ("start", "tx_start", "wr", "tx_go", "send")
UART_TX_BUSY = ("busy", "tx_busy", "tx_active")
