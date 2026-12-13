# Specification — 2:1 byte mux

DUT: byte_mux

| Signal | Direction | Width | Description          |
|--------|-----------|-------|----------------------|
| sel    | input     | 1-bit | selects b when high  |
| a      | input     | 8-bit | data input a         |
| b      | input     | 8-bit | data input b         |
| y      | output    | 8-bit | selected data        |

REQ-1: y shall equal a when sel is 0.
REQ-2: y shall equal b when sel is 1.
