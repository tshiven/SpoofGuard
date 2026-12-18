// Byte ring buffer for the recorded samples (two 4-bit I/Q samples per byte), built so
// the tools map it onto the FPGA's block RAM. The UART side writes bytes at a
// "tentative" pointer while a DATA frame is still arriving; only when the frame's
// checksum is good does `commit` move the committed pointer up, otherwise `abort`
// rolls the tentative pointer back, so a corrupt frame never reaches playback.
// The playback side (replay_ctrl.v) reads at rd_ptr: rd_data always shows the byte
// at rd_ptr (block RAM reads take one clock, so the address is the NEXT pointer).
// `empty` and `free` look only at committed bytes. Pointers have one extra bit so
// full and empty are distinguishable. Fed by proto_rx.v, drained by replay_ctrl.v.
`default_nettype none

module sample_buf #(parameter AW = 15) (            // 2^AW bytes
    input  wire          clk,
    input  wire          rst,
    input  wire          flush,                     // drop everything
    input  wire          wr_en,
    input  wire [7:0]    wr_data,
    input  wire          commit,
    input  wire          abort,
    input  wire          rd_adv,                    // consume the byte now at rd_data
    output reg  [7:0]    rd_data,
    output wire          empty,
    output wire [AW:0]   free                       // bytes that can still be committed
);
    reg [7:0]  mem [0:(1 << AW) - 1];
    reg [AW:0] wr_tmp, wr_cmt, rd_ptr;

    wire [AW:0] rd_next = rd_ptr + {{AW{1'b0}}, rd_adv};

    always @(posedge clk) begin
        if (wr_en) mem[wr_tmp[AW-1:0]] <= wr_data;
        rd_data <= mem[rd_next[AW-1:0]];
    end

    always @(posedge clk) begin
        if (rst | flush) begin
            wr_tmp <= 0;
            wr_cmt <= 0;
            rd_ptr <= 0;
        end else begin
            rd_ptr <= rd_next;
            if (wr_en)       wr_tmp <= wr_tmp + 1'b1;
            else if (commit) wr_cmt <= wr_tmp;
            else if (abort)  wr_tmp <= wr_cmt;
        end
    end

    assign empty = (rd_ptr == wr_cmt);
    assign free  = (1 << AW) - (wr_cmt - rd_ptr);
endmodule

`default_nettype wire
