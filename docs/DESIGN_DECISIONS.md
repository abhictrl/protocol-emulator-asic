# Design decisions

Status date: 2026-12-24. These records describe the **selected design direction** for the host-interface redesign. They are pending implementation and verification.

They are not implementation claims, not measured results of the new interface, and not owner-approved signoff. The current working-tree baseline remains the uncommitted pin-input engine on commit `754b74d`. That baseline still uses load strobes, a `run` pin, unsynchronized host controls, no TX buffer, and five protocol pins.

H1A refined the H0 proposal using a working architectural direction. Existing architecture pages were not rewritten.

Labels used below:

- **Expected**: intended consequence of the selected direction, not yet simulated or hardened.
- **Measured**: observed on the current baseline, or recorded earlier for a named revision.
- **Open**: numerical or physical item that still needs supporting evidence.
- **Selected direction**: working choice for later RTL and tests. Not owner approval.

No historical rationale is claimed unless it is already written in the current repository.

---

## DD-001: Single 50 MHz internal clock domain

**Status:** Selected direction, pending implementation and verification

**Problem being addressed**

The chip already targets one 50 MHz clock (`info.yaml` `clock_hz`, `src/config.json` `CLOCK_PERIOD = 20`). A host-interface redesign could otherwise introduce a second internal clock, a strobe recovered from GPIO, or a derived handshake clock.

**Selected approach**

Keep one internal clock domain: the Tiny Tapeout `clk` pin, targeted at 50 MHz. All loader, buffer, handshake, reset-release, and `pio_sm` sequential logic uses that clock.

**Alternatives considered**

- A second internal clock for the host port.
- Treating a host strobe as a clock.
- Lowering the core clock to ease handshake timing.

**Engineering rationale**

The current engine, UART divider math, and harden settings are already built around one 50 MHz domain. The host protocol is asynchronous at the pins, but it can still be implemented in the existing clock domain after control synchronization.

**Advantages and disadvantages**

- Expected advantage: one STA clock, one reset strategy, and no new generated clocks.
- Expected disadvantage: handshake latency is quantized to 20 ns cycles plus pad and GPIO delay.
- Disadvantage: 50 MHz closure remains unproven for both the current pin-input tree and this direction.

**Verification requirements**

- RTL benches run from a 50 MHz clock.
- Later harden keeps `CLOCK_PERIOD = 20` unless a measured timing failure is accepted.
- CDC checks belong to DD-002 and DD-009.

**Conditions for reconsideration**

- Post-route timing cannot close at 20 ns after the redesign.
- Tiny Tapeout or the demo board requires a different `clk` frequency.
- A measured protocol requirement cannot be met with a single 50 MHz domain.

**Measured baseline, not a result of this decision**

H0 and H1A `make verify` and cocotb used 50 MHz / 20 ns shell timing on the current pin-input tree. Physical closure of that tree is still unmeasured. Last recorded harden numbers belong to `754b74d`.

---

## DD-002: Asynchronous host GPIO communication

**Status:** Selected direction, pending implementation and verification

**Problem being addressed**

The current load path accepts a byte on every clock that the strobe is high (`src/pio_sm.sv` lines 259–269). Host `din_valid` and `rx_read` are not synchronized. An RP2350 GPIO host is not a cycle-accurate peer of the ASIC clock.

**Selected approach**

Treat host data and handshake pins as asynchronous GPIO. The ASIC may assume only that the host can drive and sample levels, hold bundled data stable, and follow the four-phase rules in `docs/HOST_INTERFACE_SPEC.md`.

**Alternatives considered**

- Keep the current pulse/level contract and require a synchronous host.
- Add synchronizers to the existing strobes without changing the handshake.
- Use a host-supplied clock on a spare pin.

**Engineering rationale**

Current benches change stimulus on `negedge clk`. That proves the RTL under a synchronous testbench. It is not evidence that demo-board GPIO can emit a one-clock ASIC pulse.

**Advantages and disadvantages**

- Expected advantage: load and data transfer no longer depend on a one-cycle ASIC pulse.
- Expected advantage: host controls can be synchronized without sampling a narrow strobe.
- Expected disadvantage: each byte costs a full request/acknowledge round trip.
- Expected disadvantage: firmware becomes responsible for setup, hold, and idle recovery.

**Verification requirements**

- Drive handshake pins off the ASIC sampling edge and hold them for multiple clocks.
- Include requests that stay high for many cycles.
- Keep physical GPIO timing as a later board/CDC item. Numerical hold times remain Open.

**Conditions for reconsideration**

- The chosen host can guarantee cycle-accurate strobes relative to `clk`.
- Measured handshake latency prevents a required protocol from being demonstrated.
- Pin budget forces a return to the current three-control-pin contract.

---

## DD-003: Four-phase request/acknowledge handshakes

**Status:** Selected direction, pending implementation and verification

**Problem being addressed**

The current host port has no acknowledge for load writes or `pull` consumption. `din_ready` is internal only. Asynchronous GPIO needs a closed-loop indication that the chip has observed the request and that the host has observed completion.

**Selected approach**

Use four-phase, return-to-idle handshakes. Distinguish two events:

- **Storage accept**: the ASIC has captured the byte into its destination and raised acknowledge.
- **Completed handshake**: request and acknowledge have both returned low.

Load, TX, and RX use the same four-phase shape. On RX, the chip is the requester (`rx_valid`) and the host is the completer (`rx_ack`).

**Alternatives considered**

- Two-phase toggle handshake on the same pins.
- Pulse strobes with synchronized edge detect and no acknowledge.
- Keep `rx_read` as a held level and add acknowledge only on TX.

**Engineering rationale**

Four-phase levels are easy to drive from GPIO and easy to score in simulation. Return-to-idle gives a defined recovery point after reset. Counting completed handshakes, rather than storage accepts, is what makes the 66th load byte safe to reuse as a TX request pin.

**Advantages and disadvantages**

- Expected advantage: each transfer has an explicit completion event.
- Expected advantage: prolonged request levels are legal.
- Expected disadvantage: four pin transitions per byte, plus synchronizer delay.
- Expected disadvantage: a stuck request or acknowledge stalls that channel.

**Verification requirements**

- Directed four-phase sequences for load, TX, and RX.
- Tests that a storage accept is not treated as handshake completion.
- Prolonged request and acknowledge cases.
- Reset in each handshake phase.

**Conditions for reconsideration**

- Measured byte latency is too high for the host or protocol demos.
- A two-phase protocol is later specified with equal reset and CDC evidence.

---

## DD-004: Single-byte TX and RX buffers

**Status:** Selected direction, pending implementation and verification

**Problem being addressed**

The current engine has no TX buffer. `pull` samples combinational `ui_in` and `din_valid` on the tick. RX already has a one-byte holding register. If TX acknowledge waited for `pull`, the host would have to hold data until an instruction tick.

**Selected approach**

- Add a one-byte TX buffer between the host port and `pull`.
- Keep a one-byte RX buffer.
- Clear TX occupancy on actual consumption, equivalent to `run && tick && take_din`, not on speculative preview and not solely on registered `din_ready`.
- Present RX data for at least one complete ASIC clock before `rx_valid` rises.

**Alternatives considered**

- No TX buffer; acknowledge only when `pull` consumes the byte.
- Two-entry or deeper FIFOs.
- Clear TX occupancy from the delayed `din_ready` pulse.

**Engineering rationale**

A one-byte TX buffer lets the chip acknowledge after capture. Registered `din_ready` is retained for compatibility, but it is one clock late and cannot be the occupancy clear, especially at divider 1.

**Advantages and disadvantages**

- Expected advantage: host TX and RX servicing can overlap.
- Expected advantage: `pull` takes a local registered byte.
- Expected disadvantage: one byte of elasticity only.
- Expected disadvantage: a program stalled on `push` can still fill the TX buffer and then stall the host.

**Verification requirements**

- TX accept into an empty buffer and backpressure when full.
- Divider-1 consume must not reuse the same buffered byte on the next tick.
- Speculative preview must not clear occupancy.
- RX data stable for one full clock before `rx_valid`.

**Conditions for reconsideration**

- Throughput measurements show that one-byte buffering drops required traffic. See DD-012.
- The existing RX register cannot meet the divider-independent handshake without a second RX slot.

---

## DD-005: TX acknowledgement upon buffer acceptance

**Status:** Selected direction, pending implementation and verification

**Problem being addressed**

If `tx_ack` rose only when `pull` consumed the byte, the host would remain blocked in the TX handshake while the engine was stalled, including stalls caused by an unread RX byte.

**Selected approach**

Raise `tx_ack` / `load_ack` only after storage accept: instruction-memory/divider storage during load, or the TX buffer during execution. Do not wait for `pull` before acknowledging a TX byte. Acknowledge is not handshake completion.

**Alternatives considered**

- Acknowledge when `pull` consumes the byte.
- Acknowledge immediately on synchronized request, before checking buffer space.
- No acknowledge; host times the transfer.

**Engineering rationale**

Acknowledge-on-accept decouples GPIO completion from the instruction divider. Backpressure is expressed by withholding acknowledge while the TX buffer is full.

**Advantages and disadvantages**

- Expected advantage: the host can complete a TX handshake before `pull`.
- Expected advantage: a single-threaded host can often finish TX and then service RX.
- Expected disadvantage: acknowledge no longer means the protocol has used the byte.
- Expected disadvantage: firmware must not treat `tx_ack` as “frame sent.”

**Verification requirements**

- `tx_ack` rises while the engine is stalled on `pull` or `push`, if the TX buffer was empty.
- `tx_ack` does not rise while the TX buffer is full.
- After a completed TX handshake, `pull` later receives that same byte exactly once.
- Load acknowledge still occurs for each of the 66 image bytes.

**Conditions for reconsideration**

- A later host contract needs acknowledge to mean protocol consumption.
- Buffering is removed.
- Measured races show accept-acknowledge can lose or duplicate bytes.

---

## DD-006: Four programmable protocol pins

**Status:** Selected direction, pending implementation and verification

**Problem being addressed**

The dedicated handshake pins are `tx_req`/`load_req`, `tx_ack`/`load_ack`, `rx_valid`, and `rx_ack`. Tiny Tapeout provides eight `uio` pins. Four host pins plus five protocol pins do not fit.

**Selected approach**

- Map protocol pins 0–3 onto `uio[5:2]`.
- During the later RTL migration, reduce internal `pins` and `pindirs` registers to four bits.
- Preserve the 16-bit instruction encoding.
- Assembler rejects pin indexes greater than 3, and rejects `set pins` / `set pindirs` immediates greater than 15.
- Raw invalid encodings have defined hardware behavior, specified in `docs/HOST_INTERFACE_SPEC.md`.

**Alternatives considered**

- Keep five protocol pins, drop dedicated `rx_valid`, and retain the current `uo_out` pin-view mux.
- Keep five protocol pins and `run`, and omit one handshake acknowledge.
- Keep 5-bit internal registers with pin 4 unbonded.

**Engineering rationale**

The required controller protocols documented for this entry fit in four pins: UART TX/RX, I2C SDA/SCL, and SPI MOSI/MISO/SCK/CS. Dedicated `rx_valid` makes RX-only `uo_out` usable. Shrinking the internal registers avoids a hidden fifth pin.

**Advantages and disadvantages**

- Expected advantage: dedicated TX and RX handshake pins, including `rx_valid`.
- Expected advantage: `uo_out` can carry RX data without muxing protocol pin values.
- Expected disadvantage: loss of protocol pin 4, second SPI chip-select, and current pin-4 tests.
- Expected disadvantage: assembler, model, RTL bounds, benches, and datasheet all change later.

**Verification requirements**

- Pin-level tests that protocol pins are only `uio[5:2]`.
- Assembler rejection of pin indexes `> 3` and pin-mask immediates `> 15`.
- Hardware tests of invalid raw encodings: ignored single-pin writes with delay retained, pin reads and waits as low, `jmp pin` as low, masks using the lower four bits.
- `set x` remains 0–31.

**Conditions for reconsideration**

- A required or chosen flexibility protocol needs five bonded pins.
- A later pin-budget review restores pin 4 and drops dedicated `rx_valid`.

---

## DD-007: Dedicated TX and RX handshake signals

**Status:** Selected direction, pending implementation and verification

**Problem being addressed**

The current shell reuses `uio[0]` as write strobe or `din_valid` depending on `run`, and it muxes `uo_out` between pin view and RX data.

**Selected approach**

Give TX/load and RX separate handshake pins:

- `uio[0]` request in
- `uio[1]` acknowledge out
- `uio[6]` `rx_valid` out
- `uio[7]` `rx_ack` in

`ui_in[7:0]` carries load and TX data. `uo_out[7:0]` carries RX data.

**Alternatives considered**

- Keep mode-muxed `uio[0]` and add only an acknowledge.
- Encode RX valid by muxing `uo_out`.
- Share one acknowledge pin between TX and RX.

**Engineering rationale**

Dedicated pins let TX and RX proceed independently and give the host a direct RX flag.

**Advantages and disadvantages**

- Expected advantage: independent channels and simpler pin roles.
- Expected advantage: protocol observation moves to the bidirectional protocol pins.
- Expected disadvantage: four `uio` pins are consumed by host handshake.
- Expected disadvantage: current benches that observe TX on `uo_out[0]` become invalid.

**Verification requirements**

- `uio_oe` drives acknowledge, `rx_valid`, and enabled protocol pins only.
- Host must not be required to drive `uio[1]` or `uio[6]`.
- Simultaneous TX and RX pin activity.
- Idle levels after reset.

**Conditions for reconsideration**

- Pin-budget review restores five protocol pins.
- A later board constraint cannot spare two host output pins.

---

## DD-008: Automatic execution after the 66th completed program-load handshake

**Status:** Selected direction, pending implementation and verification

**Problem being addressed**

The current design uses external `run` both as an execution enable and as the mux that changes `uio[0]` from load strobe to `din_valid`. The selected direction removes that pin. The engine still needs a defined moment to leave load mode.

**Selected approach**

- Remove the external `run` pin.
- Preserve an internal execution enable.
- Keep the 66-byte little-endian image.
- Enter execution mode only after the 66th four-phase handshake has completed, meaning request and acknowledge have both returned low.
- Begin divider counting on the following clock edge.
- The first instruction tick then follows the programmed divider’s normal timing, including divider 1.
- No additional load request may become TX data.
- Byte 66 never enters the TX buffer.
- Reload requires reset.

**Alternatives considered**

- Keep an external `run` pin.
- Start execution on the storage accept of byte 66, before the handshake returns to idle.
- Allow reload without reset.

**Engineering rationale**

Handshake completion is the first point at which the shared request pin is free. Starting divider counting on the following edge separates mode entry from the first tick and keeps divider-1 behavior aligned with the existing “tick every clock once counting” rule.

**Advantages and disadvantages**

- Expected advantage: no external `run` pin; partial images cannot be started by a mode pin.
- Expected advantage: load and TX share one request/acknowledge pair.
- Expected disadvantage: no pause/resume; stop requires reset, which also clears the image.
- Expected disadvantage: a bug that treats storage accept as completion can turn byte 66 into TX data.

**Verification requirements**

- No instruction execution before the 66th handshake completes.
- Divider counting starts on the clock edge after execution mode is entered.
- First tick timing matches divider 1 and divider ≥ 2 rules.
- A request held high at the end of byte 66 does not become TX data.
- The first request after completion is TX.
- Reset is required before a second image can be loaded.

**Conditions for reconsideration**

- Debug or protocol bring-up requires pause without clearing the image.
- External `run` is restored.
- Measured races show idle-after-66 cannot be made reliable.

---

## DD-009: Asynchronous reset assertion and synchronized reset deassertion

**Status:** Selected direction, pending implementation and verification

**Problem being addressed**

Current shell and `pio_sm` flops use asynchronous `rst_n` assertion and asynchronous release. Handshake outputs and synchronizers also need a defined idle state so a request held across reset cannot create a phantom transaction.

**Selected approach**

- Use one shared internal reset for the shell and the execution engine.
- Assertion is asynchronous and active low.
- Release is synchronous to `clk`.
- After release, allow the host-control synchronizers to fill with genuine external samples before counting idle observations.
- Reset-initialized zeros must not count as valid idle observations.
- Then require two consecutive synchronized idle observations of request and `rx_ack`.
- Host firmware drives `tx_req`/`load_req` and `rx_ack` low during reset.
- Numerical board-level startup timing remains Open. The specification distinguishes a conservative simulation wait from later board requirements.

**Alternatives considered**

- Keep fully asynchronous reset.
- Use fully synchronous reset, including assertion.
- Count reset-initialized synchronizer zeros as idle.
- Give the shell and engine separate reset release paths.

**Engineering rationale**

A shared internal reset keeps loader, buffers, handshake state, and `pio_sm` in one epoch. Synchronizer fill prevents reset zeros from being mistaken for a genuine idle host. Two idle observations after fill match the two-stage control synchronizers.

**Advantages and disadvantages**

- Expected advantage: cleaner reset recovery and fewer phantom accepts.
- Expected advantage: one reset epoch for shell and engine.
- Expected disadvantage: release and startup latency of several clocks.
- Expected disadvantage: benches that sample immediately after `rst_n` rises must wait.

**Verification requirements**

- Async assertion mid-load, mid-TX, mid-RX, and mid-frame.
- Release with request held high: no phantom byte.
- Release with `rx_ack` held high: no phantom RX consume.
- Reset-initialized zeros do not satisfy the idle rule.
- Protocol pins released while reset is asserted.

**Conditions for reconsideration**

- Timing reports show the reset scheme fails recovery/removal or release timing.
- Simulation shows the idle-observe rule deadlocks a legal host sequence.
- Board evidence requires a different startup wait.

---

## DD-010: Preserve the existing instruction execution pipeline

**Status:** Selected direction, pending implementation and verification

**Problem being addressed**

The current `pio_sm` pipeline is the verified core of the pin-input baseline. A host-interface change does not by itself require a new execution architecture.

**Selected approach**

Keep the instruction execution pipeline substantially unchanged. Adapt host-facing edges: load accept, TX byte presentation to `pull`, RX consume, four-bit pin registers, shared internal reset, and internal execution enable. Retain `LOAD_UART_IMAGE` for standalone verification. The Tiny Tapeout shell continues to disable it. Preserve registered `din_ready` for compatibility.

**Alternatives considered**

- Redesign the tick pipeline together with the host port.
- Remove `LOAD_UART_IMAGE`.
- Change `din_ready` from a registered pulse to a combinational strobe as the public engine handshake.

**Engineering rationale**

H0 and H1A simulation still show the current pipeline matching the tick model for 4465 clocks. Keeping `LOAD_UART_IMAGE` preserves `tb/pio_sm_tb.sv`. Registered `din_ready` can remain as an observation pulse if occupancy uses the actual consume event.

**Advantages and disadvantages**

- Expected advantage: smaller correctness surface for the first RTL change.
- Expected advantage: existing UART divider and instruction budgets can remain.
- Expected disadvantage: pin-count, reset, and consume changes still touch `pio_sm`.
- Disadvantage: standalone and shell tests will diverge further until both are updated.

**Verification requirements**

- Re-run standalone engine benches after `pio_sm` changes.
- Keep the shell from preloading the UART image.
- Do not treat a passing host-shell test as pipeline evidence unless the engine checks also run.

**Conditions for reconsideration**

- The preserved pipeline cannot present or consume buffered bytes without duplicate or lost transfers.
- Timing closure requires another pipeline split.

**Measured baseline, not a result of this decision**

H1A `pio_trace_tb` reported `TEST PASSED: 4465 model/RTL clocks` on the current pin-input tree.

---

## DD-011: Independent servicing of TX and RX transactions

**Status:** Selected direction, pending implementation and verification

**Problem being addressed**

A protocol program may stall on `pull` or on `push`. If the host port serialized TX and RX, or if firmware waited for one channel while ignoring the other, bidirectional use could stall or deadlock.

**Selected approach**

Implement TX/load and RX as independent handshake channels. Require host firmware to continue servicing RX while waiting for TX acknowledge. Document the remaining deadlock case: TX buffer full, engine stalled on `push`, host blocked on TX acknowledge and not reading RX. Firmware timeout values remain Open.

**Alternatives considered**

- One shared host FSM that completes TX before looking at RX.
- Hardware that refuses TX requests while `rx_valid` is high.
- A second state machine. That is outside the current one-engine scope.

**Engineering rationale**

Independent pins make independent servicing possible. Hardware cannot force a single-threaded host to poll both channels.

**Advantages and disadvantages**

- Expected advantage: RX can complete while a TX request is outstanding, and the reverse.
- Expected disadvantage: host firmware is more complex than a blocking send/receive loop.
- Expected disadvantage: one-byte buffers can still fill.

**Verification requirements**

- Overlapped TX and RX handshakes.
- Engine stalled on `push` while the host completes a TX accept into an empty buffer.
- Deadlock demonstration if the host ignores RX while the TX buffer is full, plus a sequence that avoids it.

**Conditions for reconsideration**

- A measured host cannot service both channels concurrently.
- A later second engine removes the shared stall.
- Deeper FIFOs change the deadlock window.

---

## DD-012: Defer deeper FIFOs pending throughput requirements

**Status:** Selected direction, pending implementation and verification

**Problem being addressed**

One-byte TX and RX buffers are enough for correctness of a stop-and-wait host, but they limit burst traffic. Deeper FIFOs would add area and verification before any protocol program has stated a throughput need.

**Selected approach**

Implement one-byte buffers first. Permit at most one TX refill bubble when the next request is already eligible. Do not add deeper FIFOs unless a later measured requirement shows that one-byte elasticity is insufficient.

**Alternatives considered**

- Two-entry TX and RX FIFOs in the first implementation.
- Same-cycle consume-and-refill with no bubble.
- No TX buffer, as in the current design.

**Engineering rationale**

The current verified programs have no measured multi-byte host burst requirement. One refill bubble avoids a combinational consume/refill loop.

**Advantages and disadvantages**

- Expected advantage: smaller first implementation and simpler conservation checks.
- Expected disadvantage: host must wait when a buffer is full.
- Expected disadvantage: a one-cycle refill bubble is allowed.

**Verification requirements**

- Full-buffer backpressure tests.
- Consecutive identical bytes with a free slot after consume.
- Divider-1 refill bubble of at most one eligible cycle, if the implementation uses a bubble.

**Conditions for reconsideration**

- A required protocol or host demo loses data or misses timing with one-byte buffers.
- Deadlock recovery requirements demand more elasticity than firmware polling can provide.

---

## Decision summary

| ID | Decision | Status |
| --- | --- | --- |
| DD-001 | Single 50 MHz internal clock | Selected direction, pending implementation and verification |
| DD-002 | Asynchronous host GPIO | Selected direction, pending implementation and verification |
| DD-003 | Four-phase handshakes; accept ≠ completion | Selected direction, pending implementation and verification |
| DD-004 | One-byte TX and RX buffers | Selected direction, pending implementation and verification |
| DD-005 | TX ack on buffer acceptance | Selected direction, pending implementation and verification |
| DD-006 | Four protocol pins; 4-bit internal registers | Selected direction, pending implementation and verification |
| DD-007 | Dedicated TX and RX handshake pins | Selected direction, pending implementation and verification |
| DD-008 | Auto-execute after 66th completed handshake | Selected direction, pending implementation and verification |
| DD-009 | Shared async-assert, sync-release reset | Selected direction, pending implementation and verification |
| DD-010 | Preserve execution pipeline; keep `LOAD_UART_IMAGE` | Selected direction, pending implementation and verification |
| DD-011 | Independent TX and RX servicing | Selected direction, pending implementation and verification |
| DD-012 | Defer deeper FIFOs | Selected direction, pending implementation and verification |

Numerical board-level timing, MTBF, and firmware timeouts remain Open. `docs/HOST_INTERFACE_SPEC.md` is the corresponding pin-level specification. Neither document is evidence that the redesign has been implemented, verified, hardened, or owner-approved.
