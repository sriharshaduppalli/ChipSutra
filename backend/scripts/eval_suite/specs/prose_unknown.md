# Specification: hash_mix block

The `hash_mix` block takes input [31:0] key and input [31:0] salt, both sampled on
input clk, and produces output [31:0] digest two cycles later. An input rst_n
clears the pipeline. The mixing function is proprietary and is not described here.

REQ-1: digest shall be stable for one full cycle after it is produced.
