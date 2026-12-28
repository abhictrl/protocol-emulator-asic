# I2C write controller

Loadable I2C controller program for the pin engine. There is no dedicated I2C hardware. The program is [sw/i2c_write.asm](../sw/i2c_write.asm). Host helpers are in [sw/i2c.py](../sw/i2c.py). Model checks are in [sw/test_i2c.py](../sw/test_i2c.py).

This page records model and integrated RTL simulation. It is not physical timing closure, silicon validation, gate-level verification, or a universal I2C compliance claim.

## Supported functionality

- Controller role only, one controller on the modeled bus.
- 50 MHz system clock.
- Standard-mode 100 kHz and Fast-mode 400 kHz.
- Programmable seven-bit address and one write data byte per transaction.
- START, address, address ACK/NACK, data, data ACK/NACK, and STOP.
- Early STOP after address NACK, with the unused payload consumed and not transmitted.
- Host-visible status.
- Repeated independent transactions without program reload.
- Open-drain SDA and SCL.

Out of scope: reads, repeated START, multi-byte payloads, 10-bit addresses, multi-controller arbitration, clock stretching, automatic retries, and RTL or ISA changes.

## Pin mapping

| Protocol pin | Tiny Tapeout pin | Role | External connection |
| --- | --- | --- | --- |
| 0 | `uio[2]` | Auxiliary shifted-data output from `OUT` | None required |
| 1 | `uio[3]` | SDA, open-drain | Pull-up required |
| 2 | `uio[4]` | SCL, open-drain | Pull-up required |
| 3 | `uio[5]` | Auxiliary address/data phase indicator | None required |

Pins 0 and 3 are firmware-owned observation outputs. They are not part of the I2C bus.

SDA and SCL pin values remain 0 for the whole program. The controller drives a line low by enabling its output, and releases the line by disabling its output. An external pull-up then raises the released line. The program never drives SDA or SCL high.

During reset and loading, protocol pins remain released and `uio_oe` stays `0x42`. Pull-ups are required while the ASIC pins are released.

## Open-drain and auxiliary readback

The shell resolves a driven protocol pad from its own output and a released pad from the external level, then samples that pad through the two-flop synchronizer.

Conditional transmission uses that readback:

1. `OUT` shifts OSR bit 0 onto pin 0.
2. One instruction tick is enough for the two-flop synchronizer at dividers 10 and 5.
3. `JMP PIN 0` distinguishes the shifted bit. Pin 0 is driven, so the sampled value is the controller's own output.
4. Logical 0 enables the SDA output. Logical 1 releases SDA.
5. SCL is released for HIGH and driven low for the next bit.

Pin 3 is 0 during the address phase and 1 during the data phase. The same eight-bit loop transmits both bytes. `X` is the bit counter.

## Host contract

Each transaction uses exactly two host TX bytes and returns one RX status byte. The host must supply both TX bytes even when the target NACKs the address.

| Field | Encoding |
| --- | --- |
| TX byte 1 | `reverse8((address << 1) \| 0)` |
| TX byte 2 | `reverse8(payload)` |
| RX `status[7:6] = 00` | Address ACK, data ACK |
| RX `status[7:6] = 10` | Address ACK, data NACK |
| RX `status[7:6] = 11` | Address NACK |
| RX `status[7:6] = 01` | Reserved or unexpected |

The lower six status bits are unspecified and ignored. After two `IN` samples, `ISR[7:6]` holds the two newest samples of the current transaction. Earlier ISR contents cannot change those two bits.

Example:

```text
Address 0x50, payload 0x96
Logical address + write: 0xA0
Raw host address byte:   0x05
Raw host payload byte:   0x69
```

Address policy: software accepts every structurally valid seven-bit value `0x00`–`0x7F`. Values `0x00`–`0x07` and `0x78`–`0x7F` are reserved by the I2C specification. The helpers report those reserved values and still encode them. The on-wire program does not give reserved addresses special handling.

```sh
python3 sw/i2c.py --scl 100000
python3 sw/i2c.py --scl 400000
python3 sw/i2c.py --address 0x50 --payload 0x96
python3 sw/i2c.py --status 0x00
```

The generator assembles the canonical source, checks the verified delay sites, rewrites only those delay fields, and emits a 66-byte host image. Unsupported frequencies are rejected.

## Instruction listing

Canonical 100 kHz encodings are shown. The 400 kHz image keeps every non-delay field and changes only the verified delay sites.

| Addr | Instruction | 100 kHz | 400 kHz | Purpose |
| --- | --- | --- | --- | --- |
| 0 | `set pins, 0` | `2000` | `2000` | Clear pin values; SDA/SCL stay 0 |
| 1 | `set pindirs, 9` | `2029` | `2029` | Drive pins 0 and 3; release SDA and SCL |
| 2 | `pull` | `6000` | `6000` | Wait for the address byte; bus idle |
| 3 | `set x, 7` | `2047` | `2047` | Eight-bit counter |
| 4 | `set pindir 1, 1 [N]` | `3583` | `2783` | START |
| 5 | `set pindir 2, 1 [2]` | `2285` | `2285` | First SCL fall |
| 6 | `out` | `4000` | `4000` | Shift the next bit onto pin 0 |
| 7 | `jmp pin 0, 10` | `006a` | `006a` | Branch on the shifted bit |
| 8 | `set pindir 1, 1 [N]` | `3483` | `2a83` | Transmit 0 |
| 9 | `jmp 11` | `000b` | `000b` | Join the common SCL path |
| 10 | `set pindir 1, 0 [N]` | `3482` | `2a82` | Transmit 1 |
| 11 | `set pindir 2, 0 [N]` | `3884` | `2984` | SCL HIGH |
| 12 | `set pindir 2, 1 [2]` | `2285` | `2285` | SCL LOW |
| 13 | `jmp x--, 6` | `0046` | `0046` | Next bit |
| 14 | `set pindir 1, 0 [N]` | `3582` | `2b82` | Release SDA for ACK |
| 15 | `set pindir 2, 0 [N]` | `3784` | `2884` | ACK clock HIGH |
| 16 | `in pin 1` | `8001` | `8001` | Sample ACK while SCL is HIGH |
| 17 | `jmp pin 3, 24` | `0378` | `0378` | Data phase ends after this clock |
| 18 | `jmp pin 1, 24` | `0178` | `0178` | Address NACK if SDA is still HIGH |
| 19 | `set pindir 2, 1 [1]` | `2185` | `2185` | Address ACK: SCL LOW |
| 20 | `set pin 3, 1` | `2067` | `2067` | Enter data phase |
| 21 | `pull` | `6000` | `6000` | Wait for the payload; SCL remains LOW |
| 22 | `set x, 7` | `2047` | `2047` | Reload the bit counter |
| 23 | `jmp 6` | `0006` | `0006` | Reuse the bit loop |
| 24 | `set pindir 2, 1 [1]` | `2185` | `2185` | Finish the ACK clock |
| 25 | `set pindir 1, 1 [N]` | `3683` | `2c83` | Drive SDA low for STOP |
| 26 | `set pindir 2, 0 [N]` | `3984` | `2984` | Release SCL for STOP |
| 27 | `set pindir 1, 0 [N]` | `3c82` | `3282` | STOP: release SDA |
| 28 | `jmp pin 3, 31` | `037f` | `037f` | Data-phase STOP already has both samples |
| 29 | `pull` | `6000` | `6000` | Address NACK: consume unused payload |
| 30 | `in pin 1` | `8001` | `8001` | Sample idle HIGH SDA so status is `11` |
| 31 | `push` | `a000` | `a000` | Publish status; PC wraps to 0 |

The program occupies all 32 instruction words. After `push`, the program counter wraps from 31 to 0 and the next transaction begins without a reload.

## Control flow

1. Initialize pin values and open-drain enables, then stall on `pull` with SDA and SCL released.
2. Generate START, drop SCL, and transmit the address byte MSB first.
3. Release SDA, issue the ACK clock, sample SDA, and decide while the target is still driving ACK. Address ACK/NACK executes both pin branches. Data ACK/NACK jumps from the phase branch and therefore needs one extra ACK HIGH tick so the final transfer clock is not shortened.
4. Address ACK: drop SCL, set pin 3, pull the payload, and reuse the bit loop.
5. Address NACK: finish the ACK clock, generate STOP, consume the unused payload, sample the idle HIGH SDA line, and publish status `11`.
6. After the data ACK clock, generate STOP and publish status `00` or `10`.

The address-NACK status sample assumes the bus is idle and pulled up after STOP. A stuck-low SDA line after STOP would make that extra sample read 0.

`JMP PIN` and `IN` execute on the tick and sample the synchronized inputs. `OUT` and the SDA/SCL direction writes are scheduling instructions. Logical-zero and logical-one paths take the same number of ticks: `JMP PIN 0` and the following SDA direction write share one tick.

## Timing

NXP UM10204 Rev. 7.0 Table 11 is the timing reference. The numbers below are programmed and model-observed digital intervals. They do not prove electrical compliance.

| Item | 100 kHz | 400 kHz |
| --- | --- | --- |
| Divider | 10 | 5 |
| Instruction tick | 200 ns | 100 ns |
| SCL LOW | 25 ticks, 5.0 us | 15 ticks, 1.5 us |
| Ordinary SCL HIGH | 25 ticks, 5.0 us | 10 ticks, 1.0 us |
| Address ACK HIGH | 26 ticks, 5.2 us | 11 ticks, 1.1 us |
| Data ACK HIGH | 25 ticks, 5.0 us | 10 ticks, 1.0 us |
| Ordinary period | 50 ticks, 10.0 us | 25 ticks, 2.5 us |
| Address ACK period | 51 ticks, 10.2 us | 26 ticks, 2.6 us |
| SDA update after SCL fall | 4 ticks, 800 ns | 4 ticks, 400 ns |
| START hold | 4.4 us | 0.8 us |
| STOP setup | 5.2 us | 1.0 us |
| Bus-free, immediate next address | 6.4 us | 2.2 us |

A scheduling instruction with delay `N` occupies `1+N` ticks. The first data bit after address ACK uses the same LOW width as ordinary bits when the payload is already waiting.

The data-phase ACK path skips the second pin branch, so the ACK HIGH delay is one tick longer than a naive HIGH calculation. That extra tick restores data ACK HIGH to the ordinary width. Address ACK HIGH is therefore one tick longer than ordinary HIGH. No nominal transfer period is shorter than 10.0 us or 2.5 us.

Distinguish four layers:

- Programmed output-enable timing is the instruction schedule.
- Resolved external timing includes pull-ups, target drive, and modeled rise delay.
- Synchronized observation is two system clocks after the pad.
- Sampling occurs only when `IN` or `JMP PIN` actually executes.

The harness can delay SDA and SCL release independently. Drive-low remains immediate. This is a digital delayed-transition model, not an analog rise-time simulation.

Resolved measurements with the modeled maximum delays:

| Case | 100 kHz | 400 kHz |
| --- | --- | --- |
| Both instantaneous, ordinary HIGH | 5.0 us | 1.0 us |
| Both at maximum rise, ordinary HIGH | 4.0 us | 0.7 us |
| Slow SCL, fast SDA, STOP setup | 4.2 us | 0.7 us |
| Fast SCL, slow SDA, STOP setup | 6.2 us | 1.3 us |
| Slow SDA, bus-free | 5.4 us | 1.9 us |

Slow SCL shortens observed HIGH and STOP setup. Slow SDA lengthens STOP setup and shortens bus-free time. All of these modeled corners remained at or above the Table 11 minima used by the checker.

## ACK, NACK, starvation, and backpressure

ACK is sampled near the end of the ACK HIGH interval, while SCL is still HIGH. The controller then branches on the synchronized SDA level before the target releases ACK.

If the host withholds the address byte, the program stalls at address 2 with SDA and SCL released. No START is generated.

If the payload is withheld after address ACK, `pull` at address 21 stalls with SCL LOW. That LOW interval stretches until the payload arrives. A 1000-clock payload stall in the model extended the first data LOW from 5.0 us to 24.6 us.

If the unused payload is withheld after address NACK, STOP has already completed. The program stalls at address 29 with the bus idle, then consumes the late payload and publishes status.

If the previous status byte is unread, `push` stalls with the bus idle. `rx_data` remains stable until retirement.

## Model verification

`sw/test_i2c.py` wraps the unchanged `Machine.tick()` model with a system-clock harness, pad resolve, two-flop synchronizer, open-drain pull-ups, and an independent write target. Transactions and every transfer-clock width are reconstructed from resolved SDA/SCL edges. The STOP SCL release is excluded from the transfer-clock count. A successful write or data NACK must show 18 transfer clocks. An address NACK must show nine.

Covered cases:

- Assembly, 32-word images, delay-site checks, and rejected frequencies.
- Idle open-drain behavior and no START before the address byte.
- Directed writes, all 256 payloads, and all 128 seven-bit addresses at both frequencies.
- Address NACK, data NACK, and a successful write after each NACK type.
- Every transfer LOW, HIGH, and period, including the final ACK clock; START hold; STOP setup; bus-free time; data setup; SDA stability while SCL is HIGH; and SDA release at ACK rises.
- Address starvation, payload starvation, unused-payload starvation, RX backpressure, and PC wrap across repeated transactions.
- Independent SDA and SCL rise delays at both frequencies, including instantaneous, intermediate, maximum, slow-SCL/fast-SDA, and fast-SCL/slow-SDA cases, for success, address NACK, and data NACK.
- Target ACK delays, including late ACK values that miss the sample point.
- In-memory mutations that restore the shortened final ACK delay or an insufficient STOP setup under slow SCL. The checker rejects both. Canonical images are not mutated on disk.
- A setup-time mutation that moves an SDA transition onto the SCL rising edge. The checker reports zero setup and rejects it.

The model does not include pad capacitance, pull-up resistor tolerance, analog rise/fall shapes, or clock stretching.

## RTL shell verification

Cocotb tests load the 66-byte images from `sw/i2c.py` through the Tiny Tapeout host pins. An independent target reconstructs START, address, ACK/NACK, payload and STOP from resolved `uio` levels. The checker measures every transfer clock from those resolved edges and excludes the STOP SCL release from the transfer-clock count.

The target and checker sample on the falling system-clock edge, after controller outputs have settled. SDA and SCL inputs are updated by read-modify-write so host handshake bits stay intact. `uio_in` writes are resolved from the driven external level rather than an immediate re-read.

Local RTL results, Verilator 5.052 and cocotb 2.0.1:

| Test | Result |
| --- | --- |
| I01 reset, load, idle pull-ups, no START before address | passed at 100 kHz and 400 kHz |
| I02 directed writes, 18 clocks, status `00` | passed |
| I03 address NACK, nine clocks, unused payload, following success | passed |
| I04 data NACK, status `10`, following success | passed |
| I05 address, payload and unused-payload starvation | passed; minimum LOW, including pre-STOP LOW, remains enforced |
| I06 unread data-NACK status `10`, second write, ordered retire `10` then `00` | passed at 100 kHz and 400 kHz |
| I07 mixed consecutive transactions without reload | passed |
| I08 reset during transfer, reload, successful write | passed |
| I09 independent rise delays and delayed ACK | passed |
| Shortened final ACK mutation | rejected |
| 1200 ns LOW during 400 kHz starvation | rejected |

Ideal-bus RTL timing matched the model schedule: ordinary LOW/HIGH 5.0/5.0 us and 1.5/1.0 us, address ACK HIGH 5.2/1.1 us, data ACK HIGH 5.0/1.0 us, START hold 4.4/0.8 us, STOP setup 5.2/1.0 us. Payload starvation may stretch a transfer LOW, but every SCL LOW, including pre-STOP LOW, must still meet the 4.7 us / 1.3 us minima. Rise-delay corners used the same digital release model as the Python harness. Drive-low remained immediate. The checker also requires that the ASIC does not drive host handshake pins `uio[0]` or `uio[7]`.

## Remaining physical work

- Gate-level simulation of the I2C program.
- Physical pull-up, rise-time, and pad timing checks.
- Confirmation that synchronized ACK sampling still meets the intended setup margin on silicon.

Do not treat these RTL results as gate-level or physical compliance.
