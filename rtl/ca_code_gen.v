module ca_code_gen (
    input wire clk,
    input wire rst,
    input wire [5:0] prn,
    input wire load,
    input wire chip_en,
    output wire chip,
    output wire epoch
);
   wire g1_feedback;
   wire g2_feedback;
    // 1. Declare G1 and G2 registers
     reg [9:0] g1;
     reg [9:0] g2;
    // 2. Calculate feedback bits
     assign g1_feedback = g1[7] ^ g1[0];
     assign g2_feedback = g2[8] ^ g2[7] ^ g2[4] ^ g2[2] ^ g2[1] ^ g2[0];
    // 3. Implement reset and shifting
    always @(posedge clk) begin
        if (rst || load) begin
            g1 <= {10{1'b1}};
            g2 <= {10{1'b1}};
        end
        else if (chip_en) begin
            g1 <=  {g1_feedback,g1[9:1]};
            g2 <=  {g2_feedback,g2[9:1]};
        end
    end

// 4. Implement PRN selection
reg [5:0] saved_prn;
reg [7:0] tap_psn;
wire g2_out;

// Store the selected PRN
always @(posedge clk) begin
    if (rst)
        saved_prn <= 6'd1;
    else if (load)
        saved_prn <= prn;
end

// Lookup table containing G2 register indices
always @(*) begin
    case (saved_prn)
        6'd1:  tap_psn = {4'd8, 4'd4};
        6'd2:  tap_psn = {4'd7, 4'd3};
        6'd3:  tap_psn = {4'd6, 4'd2};
        6'd4:  tap_psn = {4'd5, 4'd1};
        6'd5:  tap_psn = {4'd9, 4'd1};
        6'd6:  tap_psn = {4'd8, 4'd0};
        6'd7:  tap_psn = {4'd9, 4'd2};
        6'd8:  tap_psn = {4'd8, 4'd1};
        6'd9:  tap_psn = {4'd7, 4'd0};
        6'd10: tap_psn = {4'd8, 4'd7};
        6'd11: tap_psn = {4'd7, 4'd6};
        6'd12: tap_psn = {4'd5, 4'd4};
        6'd13: tap_psn = {4'd4, 4'd3};
        6'd14: tap_psn = {4'd3, 4'd2};
        6'd15: tap_psn = {4'd2, 4'd1};
        6'd16: tap_psn = {4'd1, 4'd0};
        6'd17: tap_psn = {4'd9, 4'd6};
        6'd18: tap_psn = {4'd8, 4'd5};
        6'd19: tap_psn = {4'd7, 4'd4};
        6'd20: tap_psn = {4'd6, 4'd3};
        6'd21: tap_psn = {4'd5, 4'd2};
        6'd22: tap_psn = {4'd4, 4'd1};
        6'd23: tap_psn = {4'd9, 4'd7};
        6'd24: tap_psn = {4'd6, 4'd4};
        6'd25: tap_psn = {4'd5, 4'd3};
        6'd26: tap_psn = {4'd4, 4'd2};
        6'd27: tap_psn = {4'd3, 4'd1};
        6'd28: tap_psn = {4'd2, 4'd0};
        6'd29: tap_psn = {4'd9, 4'd4};
        6'd30: tap_psn = {4'd8, 4'd3};
        6'd31: tap_psn = {4'd7, 4'd2};
        6'd32: tap_psn = {4'd6, 4'd1};
        default: tap_psn = {4'd8, 4'd4};
    endcase
end

// XOR the two selected G2 bits
assign g2_out = g2[tap_psn[7:4]] ^ g2[tap_psn[3:0]];

// Generate the current C/A chip
assign chip = g2_out ^ g1[0];

// 5. Implement chip counter and epoch
reg [9:0] chip_count;

always @(posedge clk) begin

    if (rst || load)
        chip_count <= 10'd0;

    else if (chip_en) begin

        if (chip_count == 10'd1022)
            chip_count <= 10'd0;

        else
            chip_count <= chip_count + 10'd1;
    end
end

// High whenever the current chip is the last chip.
assign epoch = (chip_count == 10'd1022);

endmodule
