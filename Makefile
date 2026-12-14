# Protocol Emulator ASIC
#
# Verilator (this machine):
#   make lint
#   make sim
#   make verify
#
# Xilinx XSIM (Vivado), equivalent for M1 UART TX:
#   xvlog -sv src/uart_tx.sv tb/uart_tx_tb.sv
#   xelab uart_tx_tb -timescale 1ns/1ps
#   xsim  uart_tx_tb -R
#
# Optional VCD from either flow:
#   make sim DUMP_VCD=1
#   xvlog -sv -d DUMP_VCD src/uart_tx.sv tb/uart_tx_tb.sv
#
# Docs (WaveDrom JSON -> committed SVG):
#   make docs
#   make verify

VERILATOR ?= verilator
WAVEDROM  ?= npx --yes wavedrom-cli

UART_SRC  := src/uart_tx.sv
UART_TB   := tb/uart_tx_tb.sv
TT_SRC    := src/pio_sm.sv src/tt_um_abhictrl_protocol_emulator.sv
TT_TB     := tb/tt_um_tb.sv
PIO_SRC   := src/pio_sm.sv
PIO_TB    := tb/pio_sm_tb.sv

WD_JSON   := $(wildcard docs/wavedrom/*.json)
WD_SVG    := $(patsubst docs/wavedrom/%.json,docs/img/%.svg,$(WD_JSON))

VERILATOR_COMMON := --binary --timing -Wall --timescale 1ns/1ps

ifeq ($(DUMP_VCD),1)
VERILATOR_COMMON += -DDUMP_VCD --trace
endif

.PHONY: lint sim sim-uart sim-tt sim-pio sim-trace model verify docs clean

lint:
	$(VERILATOR) --lint-only -Wall $(UART_SRC)
	$(VERILATOR) --lint-only -Wall --top-module tt_um_abhictrl_protocol_emulator $(TT_SRC)
	$(VERILATOR) --lint-only -Wall --top-module pio_sm $(PIO_SRC)

sim-uart:
	mkdir -p obj_dir/uart_tx_tb
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/uart_tx_tb --top-module uart_tx_tb $(UART_SRC) $(UART_TB)
	./obj_dir/uart_tx_tb/Vuart_tx_tb

sim-tt:
	mkdir -p obj_dir/tt_um_tb
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/tt_um_tb --top-module tt_um_tb $(TT_SRC) $(TT_TB)
	./obj_dir/tt_um_tb/Vtt_um_tb

sim-pio:
	mkdir -p obj_dir/pio_sm_tb
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/pio_sm_tb --top-module pio_sm_tb $(PIO_SRC) $(PIO_TB)
	./obj_dir/pio_sm_tb/Vpio_sm_tb

sim-trace:
	mkdir -p obj_dir/pio_trace_tb
	python3 -B tb/pio_trace.py > obj_dir/pio_trace.txt
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/pio_trace_tb --top-module pio_trace_tb $(PIO_SRC) tb/pio_trace_tb.sv
	./obj_dir/pio_trace_tb/Vpio_trace_tb

sim: sim-uart sim-tt sim-pio sim-trace

model:
	python3 sw/pio_model.py
	python3 -B -m unittest discover -s sw

verify: lint sim model

docs: $(WD_SVG)

docs/img/%.svg: docs/wavedrom/%.json
	mkdir -p docs/img
	$(WAVEDROM) -i $< -s $@

clean:
	rm -rf obj_dir
