// Tool check only: the counter's top bit on one pin. Not meant for the board.
module smoke_top (input wire clk, input wire rst, output wire out);
    wire [7:0] count;
    smoke_counter u_counter (.clk(clk), .rst(rst), .en(1'b1), .count(count));
    assign out = count[7];
endmodule
