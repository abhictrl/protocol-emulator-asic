# Isolated directed suite for the H5 host-interface shell.
# This Makefile is not used by the default test/Makefile regression.

SIM ?= verilator
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(PWD)/../../src
VERILOG_SOURCES = $(SRC_DIR)/host_cdc.sv $(SRC_DIR)/host_load_ctrl.sv $(SRC_DIR)/host_tx_ctrl.sv $(SRC_DIR)/host_rx_ctrl.sv $(SRC_DIR)/pio_sm.sv $(SRC_DIR)/tt_um_abhictrl_protocol_emulator.sv $(PWD)/../tb.v
TOPLEVEL = tb
COCOTB_TEST_MODULES = test_reset_load,test_rx

include $(shell cocotb-config --makefiles)/Makefile.sim
