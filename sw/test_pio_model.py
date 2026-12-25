"""Independent encoding, wire format and tick expectations."""

import unittest

from pio_model import ASM_PATH, Machine, assemble, load_stream


class AssemblerTests(unittest.TestCase):
    def test_uart_image(self):
        image = load_stream(assemble(ASM_PATH.read_text()), 434)
        prefix = bytes.fromhex("b2 01 21 20 00 60 00 20 47 20 00 40 44 00 01 20 01 00")
        self.assertEqual(image, prefix + bytes(48))

    def test_instruction_fields(self):
        program = assemble("""
            jmp x==0, end
            set x, 0x1f
            set pins, 0b10000 [1]
            set pindirs, 4 [31] ; hold for 32 ticks
            out [0]
            in pin 1 [2]
            wait 0 pin 1
            wait 1 pin 3
            push
            jmp pin 2, end
            set pin 4, 1 [1]
            set pindir 0, 1
            end:
            jmp x--, 31
        """)
        self.assertEqual(
            program[:14],
            [0x2c, 0x205f, 0x2110, 0x3f24, 0x4000, 0x8201, 0xc001, 0xc023,
             0xa000, 0x026c, 0x2169, 0x2081, 0x5f, 0],
        )
        for delay in range(32):
            self.assertEqual(assemble(f"out [{delay}]")[0], 0x4000 + 256 * delay)
            self.assertEqual(assemble(f"in pin 1 [{delay}]")[0], 0x8001 + 256 * delay)

    def test_last_address(self):
        program = assemble("jmp last\n" + "out\n" * 30 + "last:\nset pins, 31 [31]")
        self.assertEqual(program[0], 31)
        image = load_stream(program, 65535)
        self.assertEqual(image[:4], bytes.fromhex("ff ff 1f 00"))
        self.assertEqual(image[64:], bytes.fromhex("1f 3f"))

    def test_invalid_assembly(self):
        for source in (
            "", "; empty", "set", "set y, 5", "set x, -1", "set pins, 32",
            "set pins,,1", "set pins, 1 junk", "jmp", "jmp -1", "jmp 32",
            "jmp x--", "jmp missing", "jmp 0 unused", "out 1", "pull 1",
            "out [-1]", "out [32]", "out []", "out [1] [2]", "pull [0]",
            "set x, 3 [1]", "jmp 0 [2]", "loop:\nloop:\nout", "1:\nout",
            "out\n" * 33, "out\n" * 32 + "end:",
            "in pin 5", "wait 0 pin 5", "wait 2 pin 1", "jmp pin 5, 0",
            "set pin 5, 1", "set pin 1, 2", "push [1]", "wait 1 pin 1 [1]",
            "jmp pin 1, 0 [1]", "in pins, 1",
        ):
            with self.subTest(source=source), self.assertRaises(ValueError):
                assemble(source)

    def test_invalid_load(self):
        for divider in (-1, 0, 65536):
            with self.assertRaises(ValueError):
                load_stream([0] * 32, divider)
        for words in ([0] * 31, [0] * 33, [-1] * 32, [65536] * 32):
            with self.assertRaises(ValueError):
                load_stream(words, 1)

    def test_delayed_pin_changes(self):
        machine = Machine(assemble("set pindirs, 4 [2]\nset pins, 8 [1]\nset pindirs, 0"))
        trace = []
        for _ in range(6):
            machine.tick(None)
            trace.append((machine.pins, machine.pindirs))
        self.assertEqual(trace, [(1, 4)] * 3 + [(8, 4)] * 2 + [(8, 0)])

    def test_input_push_and_single_pin(self):
        waiter = Machine(assemble("wait 0 pin 1\nset pins, 4"), divider=2)
        waiter.tick(None, pin_in=0b00010)
        self.assertEqual(waiter.pc, 0)
        self.assertEqual(waiter.pins, 1)
        waiter.tick(None, pin_in=0)
        self.assertEqual(waiter.pins, 4)

        pins = Machine(assemble("set pins, 1\nset pin 2, 1\nset pin 0, 0"), divider=2)
        pins.tick(None)
        self.assertEqual(pins.pins, 1)
        pins.tick(None)
        self.assertEqual(pins.pins, 0b00101)
        pins.tick(None)
        self.assertEqual(pins.pins, 0b00100)

        rx = Machine(assemble("""
            set x, 7
        loop:
            in pin 1
            jmp x--, loop
            push
        halt:
            jmp halt
        """), divider=2)
        for _ in range(20):
            rx.tick(None, pin_in=0b00010)
            if rx.rx_valid:
                break
        self.assertTrue(rx.rx_valid)
        self.assertEqual(rx.rx_data, 0xff)
        rx.tick(None, pin_in=0b00010)
        self.assertTrue(rx.rx_valid)
        self.assertEqual(rx.rx_data, 0xff)
        rx.tick(None, rx_read=True)
        self.assertFalse(rx.rx_valid)
