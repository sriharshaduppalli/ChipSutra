// Moore FSM with enum state and one-hot outputs.
module traffic_fsm (
  input  logic clk,
  input  logic rst_n,
  input  logic car_waiting,
  output logic red,
  output logic yellow,
  output logic green
);
  typedef enum logic [1:0] {S_RED, S_GREEN, S_YELLOW} state_t;
  state_t st, nx;
  logic [3:0] tick;
  always_ff @(posedge clk or negedge rst_n)
    if (!rst_n) begin st <= S_RED; tick <= '0; end
    else begin st <= nx; tick <= (st != nx) ? '0 : tick + 1'b1; end
  always_comb begin
    nx = st;
    case (st)
      S_RED:    if (car_waiting && tick >= 4'd3) nx = S_GREEN;
      S_GREEN:  if (tick >= 4'd5) nx = S_YELLOW;
      S_YELLOW: if (tick >= 4'd1) nx = S_RED;
      default:  nx = S_RED;
    endcase
  end
  assign red    = (st == S_RED);
  assign yellow = (st == S_YELLOW);
  assign green  = (st == S_GREEN);
endmodule
