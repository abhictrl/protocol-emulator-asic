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
TT_SRC    := src/host_cdc.sv src/host_load_ctrl.sv src/host_tx_ctrl.sv src/host_rx_ctrl.sv src/pio_sm.sv src/tt_um_abhictrl_protocol_emulator.sv
TT_TB     := tb/tt_um_tb.sv
PIO_SRC   := src/pio_sm.sv
PIO_TB    := tb/pio_sm_tb.sv
PIO_PINS_TB := tb/pio_pins_tb.sv
HOST_CDC_SRC := src/host_cdc.sv
HOST_CDC_TB  := tb/host_cdc_tb.sv
HOST_LOAD_SRC := src/host_cdc.sv src/host_load_ctrl.sv src/pio_sm.sv
HOST_LOAD_TB  := tb/host_load_ctrl_tb.sv
HOST_TX_SRC   := src/host_cdc.sv src/host_load_ctrl.sv src/host_tx_ctrl.sv src/pio_sm.sv
HOST_TX_TB    := tb/host_tx_ctrl_tb.sv
HOST_RX_SRC   := src/host_cdc.sv src/host_load_ctrl.sv src/host_tx_ctrl.sv src/host_rx_ctrl.sv src/pio_sm.sv
HOST_RX_TB    := tb/host_rx_ctrl_tb.sv

WD_JSON   := $(wildcard docs/wavedrom/*.json)
WD_SVG    := $(patsubst docs/wavedrom/%.json,docs/img/%.svg,$(WD_JSON))

VERILATOR_COMMON := --binary --timing --assert -Wall --timescale 1ns/1ps
H7_CHK := tb/cdc_startup_chk.sv tb/load_exec_chk.sv tb/tx_buf_chk.sv tb/rx_path_chk.sv tb/pio_exec_chk.sv tb/shell_pin_chk.sv tb/shell_h7_chk.sv

ifeq ($(DUMP_VCD),1)
VERILATOR_COMMON += -DDUMP_VCD --trace
endif

.PHONY: lint lint-host-cdc lint-host-load lint-host-tx lint-host-rx sim sim-uart sim-tt sim-pio sim-pins sim-trace sim-host-cdc sim-host-load sim-host-tx sim-host-rx sim-rand-smoke sim-rand-ext sim-rand-replay model verify docs clean

lint:
	$(VERILATOR) --lint-only -Wall $(UART_SRC)
	$(VERILATOR) --lint-only -Wall --top-module tt_um_abhictrl_protocol_emulator $(TT_SRC)
	$(VERILATOR) --lint-only -Wall --top-module pio_sm $(PIO_SRC)

lint-host-cdc:
	$(VERILATOR) --lint-only -Wall --top-module host_cdc $(HOST_CDC_SRC)

lint-host-load:
	$(VERILATOR) --lint-only -Wall --top-module host_load_ctrl src/host_load_ctrl.sv

lint-host-tx:
	$(VERILATOR) --lint-only -Wall --top-module host_tx_ctrl src/host_tx_ctrl.sv

lint-host-rx:
	$(VERILATOR) --lint-only -Wall --top-module host_rx_ctrl src/host_rx_ctrl.sv

sim-uart:
	mkdir -p obj_dir/uart_tx_tb
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/uart_tx_tb --top-module uart_tx_tb $(UART_SRC) $(UART_TB)
	./obj_dir/uart_tx_tb/Vuart_tx_tb

sim-tt:
	mkdir -p obj_dir/tt_um_tb
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/tt_um_tb --top-module tt_um_tb $(TT_SRC) $(H7_CHK) $(TT_TB)
	./obj_dir/tt_um_tb/Vtt_um_tb

sim-pio:
	mkdir -p obj_dir/pio_sm_tb
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/pio_sm_tb --top-module pio_sm_tb $(PIO_SRC) tb/pio_exec_chk.sv $(PIO_TB)
	./obj_dir/pio_sm_tb/Vpio_sm_tb

sim-pins:
	mkdir -p obj_dir/pio_pins_tb
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/pio_pins_tb --top-module pio_pins_tb $(PIO_SRC) tb/pio_exec_chk.sv $(PIO_PINS_TB)
	./obj_dir/pio_pins_tb/Vpio_pins_tb

sim-trace:
	mkdir -p obj_dir/pio_trace_tb
	python3 -B tb/pio_trace.py > obj_dir/pio_trace.txt
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/pio_trace_tb --top-module pio_trace_tb $(PIO_SRC) tb/pio_exec_chk.sv tb/pio_trace_tb.sv
	./obj_dir/pio_trace_tb/Vpio_trace_tb

# Randomized standalone-engine regression. Not part of make verify.
sim-rand-smoke:
	mkdir -p obj_dir/pio_rand obj_dir/pio_rand_tb
	python3 -B tb/pio_rand.py --self-check
	python3 -B tb/pio_rand.py --mode smoke --out obj_dir/pio_rand
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/pio_rand_tb --top-module pio_rand_tb $(PIO_SRC) tb/pio_exec_chk.sv tb/pio_rand_tb.sv
	./obj_dir/pio_rand_tb/Vpio_rand_tb +TRACE=obj_dir/pio_rand/trace.txt +FAIL=obj_dir/pio_rand/fail.txt +COV=obj_dir/pio_rand/rtl_coverage.txt

sim-rand-ext:
	mkdir -p obj_dir/pio_rand_ext obj_dir/pio_rand_tb
	python3 -B tb/pio_rand.py --mode extended --out obj_dir/pio_rand_ext
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/pio_rand_tb --top-module pio_rand_tb $(PIO_SRC) tb/pio_exec_chk.sv tb/pio_rand_tb.sv
	./obj_dir/pio_rand_tb/Vpio_rand_tb +TRACE=obj_dir/pio_rand_ext/trace.txt +FAIL=obj_dir/pio_rand_ext/fail.txt +COV=obj_dir/pio_rand_ext/rtl_coverage.txt

TICKS ?= 128
MODE ?= smoke

sim-rand-replay:
	mkdir -p obj_dir/pio_rand_replay obj_dir/pio_rand_tb
ifeq ($(DEDICATED),)
	python3 -B tb/pio_rand.py --mode $(MODE) --seed $(SEED) --program $(PROGRAM) --ticks $(TICKS) --out obj_dir/pio_rand_replay
else
	python3 -B tb/pio_rand.py --dedicated $(DEDICATED) --out obj_dir/pio_rand_replay
endif
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/pio_rand_tb --top-module pio_rand_tb $(PIO_SRC) tb/pio_exec_chk.sv tb/pio_rand_tb.sv
	./obj_dir/pio_rand_tb/Vpio_rand_tb +TRACE=obj_dir/pio_rand_replay/trace.txt +FAIL=obj_dir/pio_rand_replay/fail.txt +COV=obj_dir/pio_rand_replay/rtl_coverage.txt

sim-host-cdc:
	mkdir -p obj_dir/host_cdc_tb
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/host_cdc_tb --top-module host_cdc_tb $(HOST_CDC_SRC) tb/cdc_startup_chk.sv $(HOST_CDC_TB)
	./obj_dir/host_cdc_tb/Vhost_cdc_tb

sim-host-load:
	mkdir -p obj_dir/host_load_ctrl_tb
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/host_load_ctrl_tb --top-module host_load_ctrl_tb $(HOST_LOAD_SRC) tb/cdc_startup_chk.sv tb/load_exec_chk.sv tb/pio_exec_chk.sv $(HOST_LOAD_TB)
	./obj_dir/host_load_ctrl_tb/Vhost_load_ctrl_tb

sim-host-tx:
	mkdir -p obj_dir/host_tx_ctrl_tb
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/host_tx_ctrl_tb --top-module host_tx_ctrl_tb $(HOST_TX_SRC) tb/cdc_startup_chk.sv tb/load_exec_chk.sv tb/tx_buf_chk.sv tb/pio_exec_chk.sv $(HOST_TX_TB)
	./obj_dir/host_tx_ctrl_tb/Vhost_tx_ctrl_tb

sim-host-rx:
	mkdir -p obj_dir/host_rx_ctrl_tb
	$(VERILATOR) $(VERILATOR_COMMON) --Mdir obj_dir/host_rx_ctrl_tb --top-module host_rx_ctrl_tb $(HOST_RX_SRC) $(H7_CHK) $(HOST_RX_TB)
	./obj_dir/host_rx_ctrl_tb/Vhost_rx_ctrl_tb

sim: sim-uart sim-tt sim-pio sim-pins sim-trace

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
