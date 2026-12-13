# ev_counter specification

Module: ev_counter

An 8-bit event counter. It counts rising edges of `clk` while `en` is high and
clears to zero on an active-low asynchronous reset.

## Ports

- input clk
- input rst_n
- input en
- output [7:0] count

## Requirements

REQ-1: count shall reset to 0 when rst_n is low.
REQ-2: count shall increment by one on each clk edge where en is high.
REQ-3: count shall hold its value when en is low.
