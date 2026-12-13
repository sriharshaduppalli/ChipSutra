// Parameterised widths: [WIDTH-1:0] must resolve from the default parameter.
module param_adder #(
  parameter int WIDTH = 12
) (
  input  logic [WIDTH-1:0] a,
  input  logic [WIDTH-1:0] b,
  input  logic             cin,
  output logic [WIDTH-1:0] sum,
  output logic             cout
);
  assign {cout, sum} = a + b + cin;
endmodule
