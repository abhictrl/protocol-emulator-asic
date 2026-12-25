# Isolated cocotb smoke test for host verification helpers.
# This Makefile is not used by the default test/Makefile regression.

SIM ?= verilator
TOPLEVEL_LANG ?= verilog
VERILOG_SOURCES = $(PWD)/tb_host_smoke.v
TOPLEVEL = tb_host_smoke
COCOTB_TEST_MODULES = test_host_smoke
MODULE = test_host_smoke
COMPILE_ARGS += -I$(PWD)

include $(shell cocotb-config --makefiles)/Makefile.sim
