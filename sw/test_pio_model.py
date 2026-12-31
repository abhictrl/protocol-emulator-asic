"""Independent encoding, wire format and tick expectations."""

import unittest

from pio_model import ASM_PATH, Machine, assemble, encode, load_stream


def raw_program(words):
    return list(words) + [0] * (32 - len(words))


class AssemblerTests(unittest.TestCase):
    def test_uart_image(self):
        image = load_stream(assemble(ASM_PATH.read_text()), 434)
        prefix = bytes.fromhex("b2 01 21 20 00 60 00 20 47 20 00 40 44 00 01 20 01 00")
        self.assertEqual(image, prefix + bytes(48))

    def test_instruction_fields(self):
        program = assemble("""
            jmp x==0, end
            set x, 0x1f
            set pins, 0b1000 [1]
            set pindirs, 4 [31] ; hold for 32 ticks
            out [0]
            in pin 1 [2]
            wait 0 pin 1
            wait 1 pin 3
            push
            jmp pin 2, end
            set pin 3, 1 [1]
            set pindir 0, 1
            end:
            jmp x--, 31
        """)
        self.assertEqual(
            program[:14],
            [0x2c, 0x205f, 0x2108, 0x3f24, 0x4000, 0x8201, 0xc001, 0xc023,
             0xa000, 0x026c, 0x2167, 0x2081, 0x5f, 0],
        )
        for delay in range(32):
            self.assertEqual(assemble(f"out [{delay}]")[0], 0x4000 + 256 * delay)
            self.assertEqual(assemble(f"in pin 1 [{delay}]")[0], 0x8001 + 256 * delay)
        for pin in range(4):
            self.assertEqual(assemble(f"in pin {pin}")[0], 0x8000 + pin)
            self.assertEqual(assemble(f"wait 0 pin {pin}")[0], 0xC000 + pin)
            self.assertEqual(assemble(f"jmp pin {pin}, 0")[0], (pin << 8) | 0x60)
            self.assertEqual(assemble(f"set pin {pin}, 1")[0], 0x2060 | ((pin << 1) | 1))
        for mask in range(16):
            self.assertEqual(assemble(f"set pins, {mask}")[0], 0x2000 + mask)
            self.assertEqual(assemble(f"set pindirs, {mask}")[0], 0x2020 + mask)
        self.assertEqual(assemble("set x, 31")[0], 0x205F)
        self.assertEqual(assemble("jmp 31")[0], 31)

    def test_last_address(self):
        program = assemble("jmp last\n" + "out\n" * 30 + "last:\nset pins, 15 [31]")
        self.assertEqual(program[0], 31)
        image = load_stream(program, 65535)
        self.assertEqual(image[:4], bytes.fromhex("ff ff 1f 00"))
        self.assertEqual(image[64:], bytes.fromhex("0f 3f"))

    def test_invalid_assembly(self):
        for source in (
            "", "; empty", "set", "set y, 5", "set x, -1", "set pins, 16",
            "set pins, 32", "set pindirs, 16", "set pindirs, 31",
            "set pins,,1", "set pins, 1 junk", "jmp", "jmp -1", "jmp 32",
            "jmp x--", "jmp missing", "jmp 0 unused", "out 1", "pull 1",
            "out [-1]", "out [32]", "out []", "out [1] [2]", "pull [0]",
            "set x, 3 [1]", "jmp 0 [2]", "loop:\nloop:\nout", "1:\nout",
            "out\n" * 33, "out\n" * 32 + "end:",
            "in pin 4", "in pin 5", "wait 0 pin 4", "wait 0 pin 5",
            "wait 2 pin 1", "jmp pin 4, 0", "jmp pin 5, 0",
            "set pin 4, 1", "set pin 5, 1", "set pin 1, 2", "push [1]",
            "wait 1 pin 1 [1]", "jmp pin 1, 0 [1]", "in pins, 1",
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
        waiter.tick(None, pin_in=0b0010)
        self.assertEqual(waiter.pc, 0)
        self.assertEqual(waiter.pins, 1)
        waiter.tick(None, pin_in=0)
        self.assertEqual(waiter.pins, 4)

        pins = Machine(assemble("set pins, 1\nset pin 2, 1\nset pin 0, 0"), divider=2)
        pins.tick(None)
        self.assertEqual(pins.pins, 1)
        pins.tick(None)
        self.assertEqual(pins.pins, 0b0101)
        pins.tick(None)
        self.assertEqual(pins.pins, 0b0100)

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
            rx.tick(None, pin_in=0b1111)
            if rx.rx_valid:
                break
        self.assertTrue(rx.rx_valid)
        self.assertEqual(rx.rx_data, 0xff)
        rx.tick(None, pin_in=0b1111)
        self.assertTrue(rx.rx_valid)
        self.assertEqual(rx.rx_data, 0xff)
        rx.tick(None, rx_read=True)
        self.assertFalse(rx.rx_valid)

    def test_raw_invalid_encodings(self):
        ignored = Machine(raw_program([
            encode(0b001, 0, 0b000, 0b0100),
            encode(0b001, 2, 0b011, (4 << 1) | 1),
            encode(0b001, 0, 0b000, 0b1000),
        ]), divider=2)
        ignored.tick(None)
        self.assertEqual(ignored.pins, 0b0100)
        ignored.tick(None)
        self.assertEqual(ignored.pins, 0b0100)
        self.assertEqual(ignored.hold, 2)
        ignored.tick(None)
        ignored.tick(None)
        self.assertEqual(ignored.pins, 0b0100)
        ignored.tick(None)
        self.assertEqual(ignored.pins, 0b1000)

        sampled = Machine(raw_program([
            encode(0b100, 0, 0, 0),
            encode(0b100, 0, 0, 4),
            encode(0b100, 0, 0, 31),
        ]), divider=2)
        sampled.tick(None, pin_in=0b1111)
        self.assertEqual(sampled.isr, 0x80)
        sampled.tick(None, pin_in=0b1111)
        self.assertEqual(sampled.isr, 0x40)
        sampled.tick(None, pin_in=0b1111)
        self.assertEqual(sampled.isr, 0x20)

        wait0 = Machine(raw_program([
            encode(0b110, 0, 0, 5),
            encode(0b001, 0, 0, 7),
        ]), divider=2)
        wait0.tick(None, pin_in=0b1111)
        self.assertEqual(wait0.pins, 0b0111)

        wait1 = Machine(raw_program([
            encode(0b110, 0, 1, 9),
            encode(0b001, 0, 0, 7),
        ]), divider=2)
        wait1.tick(None, pin_in=0b1111)
        self.assertEqual(wait1.pc, 0)
        self.assertEqual(wait1.pins, 0b0001)

        jump = Machine(raw_program([
            encode(0b000, 8, 0b011, 3),
            encode(0b001, 0, 0, 2),
            0,
            encode(0b001, 0, 0, 8),
        ]), divider=2)
        jump.tick(None, pin_in=0b0001)
        self.assertEqual(jump.pins, 0b0010)

        masks = Machine(raw_program([
            encode(0b001, 0, 1, 31),
            encode(0b001, 0, 0, 31),
        ]), divider=2)
        masks.tick(None)
        self.assertEqual(masks.pindirs, 0b1111)
        masks.tick(None)
        self.assertEqual(masks.pins, 0b1111)

        out = Machine(raw_program([
            encode(0b001, 0, 0, 0b1110),
            encode(0b010, 0, 0, 0),
        ]), divider=2)
        out.tick(None)
        self.assertEqual(out.pins, 0b1110)
        out.tick(None)
        self.assertEqual(out.pins, 0b1110)

        wide = Machine(raw_program([encode(0b001, 0, 0b010, 31)]), divider=2)
        wide.tick(None)
        self.assertEqual(wide.x, 31)

    def test_reserved_and_invalid_set_are_previewable_instant_nops(self):
        # Address 0 is an instant NOP, then set x, 1 / set pins, 10 / jmp 0.
        # Divider 1 has a two-instruction budget and no preview clock.
        # Divider >= 2 may preview the NOP and set x, then schedule set pins.
        follow = [
            encode(0b001, 0, 0b010, 1),  # set x, 1
            encode(0b001, 0, 0b000, 10),  # set pins, 10
            encode(0b000, 0, 0, 0),  # jmp 0
        ]
        for word0 in (0xE000, 0x20A0, 0x20C0, 0x20E0):
            program = raw_program([word0, *follow])
            with self.subTest(word0=f"0x{word0:04X}", divider=1):
                machine = Machine(program, divider=1)
                machine.tick(None)
                self.assertEqual((machine.pc, machine.x, machine.pins), (2, 1, 0b0001))
            for divider in (2, 5):
                with self.subTest(word0=f"0x{word0:04X}", divider=divider):
                    machine = Machine(program, divider=divider)
                    machine.tick(None)
                    self.assertEqual((machine.pc, machine.x, machine.pins), (3, 1, 10))
