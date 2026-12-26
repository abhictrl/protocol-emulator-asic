# Isolated directed suite for the H3B host-interface shell.
# This Makefile is not used by the default test/Makefile regression.
#
# D09 requires runtime TX buffering and is deferred to H4. The D09 test
# remains in test_reset_load.py unchanged. H3B selects every other test
# in that module.

SIM ?= verilator
TOPLEVEL_LANG ?= verilog
SRC_DIR = $(PWD)/../../src
VERILOG_SOURCES = $(SRC_DIR)/host_cdc.sv $(SRC_DIR)/host_load_ctrl.sv $(SRC_DIR)/pio_sm.sv $(SRC_DIR)/tt_um_abhictrl_protocol_emulator.sv $(PWD)/../tb.v
TOPLEVEL = tb
COCOTB_TEST_MODULES = test_reset_load
MODULE = test_reset_load
# H3B selection. D09 remains in test_reset_load.py and is excluded until H4
# because it requires runtime TX buffering. The comma-separated TESTCASE list
# avoids Make/shell filter metacharacters.
COCOTB_TESTCASE ?= d01_reset_and_startup,d02_reset_during_partial_loading,d05_controls_held_across_reset,d06_incomplete_program,d07_complete_program,d08_held_final_request,d10_final_instruction_memory_word,d11_internal_pin4_isolated,d12_post_load_request_ignored

include $(shell cocotb-config --makefiles)/Makefile.sim
