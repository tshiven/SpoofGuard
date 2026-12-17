//Main purpose is to find chip_en as defined in ca_code_gen.v
//We use an NCO for this

module phase_acc #(parameter W = 32) (
    input wire clk,
    input wire rst,
    input wire en,
    input wire [W-1:0] fcw,
    output reg [W-1:0] phase,
    output reg carry
);

    wire[W:0] sum;
    assign sum = fcw + phase; 
    always @(posedge clk) begin
        if (rst) begin
            carry <= 0;
            phase <= {W{1'b0}};
        end 
        else if (en) begin
        if (sum[W] == 1'b1) carry <= 1;
        else carry <= 1'd0;
        phase <= sum[W-1:0];
        end
        else carry <= 1'd0; 
    end
// Carry indicates overflow during the latest enabled addition.
// Phase stores accumulated progress modulo 2^W.
// Sum represents the proposed next phase, including overflow.

endmodule
