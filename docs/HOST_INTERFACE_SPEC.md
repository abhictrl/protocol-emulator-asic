# Host interface specification

Status: **Selected direction, pending implementation and verification**. Date: 2026-12-24.

This document specifies the working host-interface direction for `tt_um_abhictrl_protocol_emulator`. It is the target contract, not owner-approved signoff. The H6 working-tree shell implements reset/CDC, four-phase program loading, automatic execution, one-byte TX buffering, the four-phase RX handshake, the handshake pin map, and four-bit internal protocol pins.

Related decisions are in [DESIGN_DECISIONS.md](DESIGN_DECISIONS.md). Items marked **Open** still need supporting evidence. This H1A revision closes the H0 pin-count, invalid-encoding, consume-event, reset-idle, and execution-entry ambiguities as selected direction only.

---

## 1. Scope and pin mapping

The ASIC has one internal clock, `clk`, targeted at 50 MHz. Host GPIO is asynchronous to that clock. Protocol wires on the bidirectional pins are also asynchronous to that clock.

| Pin | Direction | Reset / idle | Function |
| --- | --- | --- | --- |
| `ui_in[7:0]` | Input | ignored while request is low | Load byte, then TX byte |
| `uo_out[7:0]` | Output | `8'h00` after reset | RX data |
| `uio[0]` | Input | host must drive 0 | `tx_req` / `load_req` |
| `uio[1]` | Output | 0 | `tx_ack` / `load_ack` |
| `uio[2]` | Bidirectional | released | Protocol pin 0 |
| `uio[3]` | Bidirectional | released | Protocol pin 1 |
| `uio[4]` | Bidirectional | released | Protocol pin 2 |
| `uio[5]` | Bidirectional | released | Protocol pin 3 |
| `uio[6]` | Output | 0 | `rx_valid` |
| `uio[7]` | Input | host must drive 0 | `rx_ack` |
| `clk` | Input | — | 50 MHz target |
| `rst_n` | Input | — | Active-low reset |
| `ena` | Input | — | Unused by this direction, matching the current shell |

`uio[0]` and `uio[7]` are never driven by the ASIC. `uio[1]` and `uio[6]` are always driven by the ASIC after configuration. Protocol pins are driven only when the running program sets the corresponding output enable.

There is no external `run` pin. An internal execution enable remains. There is no pin-view mux on `uo_out`. Protocol transmit is observed on the protocol pins.

Internal `pins` and `pindirs` become four bits during the later RTL migration. Reset pin values become `4'b0001` so protocol pin 0 still resets high while released.

`LOAD_UART_IMAGE` remains available for standalone `pio_sm` verification. The Tiny Tapeout shell continues to instantiate `pio_sm` with `LOAD_UART_IMAGE = 0`.

```text
Host                         ASIC
ui_in[7:0]  ---------------> data
uio[0]      ---------------> tx_req / load_req
uio[1]      <--------------- tx_ack / load_ack
uo_out[7:0] <--------------- RX data
uio[6]      <--------------- rx_valid
uio[7]      ---------------> rx_ack
uio[5:2]    <--------------> protocol pins 3..0
```

---

## 2. Clocking and CDC

### 2.1 Requirements

1. All internal sequential logic uses `clk`. The redesign shall not add a second internal clock domain.
2. Host GPIO and protocol inputs are asynchronous to `clk`.
3. Asynchronous **controls** that enter the clock domain shall pass through a two-stage synchronizer:
   - `tx_req` / `load_req`
   - `rx_ack`
   - protocol pin inputs
   - reset release, see Section 3
4. Handshake **outputs** `tx_ack` / `load_ack` and `rx_valid` shall be registered.
5. `ui_in[7:0]` is bundled data. The ASIC shall not synchronize those eight bits independently.
6. The host shall hold `ui_in[7:0]` stable from before it raises request through request withdrawal. Observing acknowledge high is not permission to change the data while request remains high.
7. The ASIC shall capture `ui_in[7:0]` only after the synchronized request is seen high, and only when the destination can accept the byte.
8. RX data on `uo_out[7:0]` shall be stable for at least one complete ASIC clock before `rx_valid` rises, and shall remain stable until the RX handshake completes.
9. A four-phase channel shall return to idle before that channel starts another transaction.

### 2.2 Bundled-data rule

The data bus is coherent only because the requester holds it still while the control handshake is outstanding. For load and TX, `ui_in[7:0]` shall remain stable from before request assertion through request withdrawal. Changing `ui_in` at any time while request is high, including after acknowledge has risen and before request falls, makes the captured byte undefined. If the ASIC changes `uo_out` while `rx_valid` is high, the host sample is undefined. Numerical physical hold times remain Open.

### 2.3 Storage accept versus completed handshake

These events are distinct:

| Event | Meaning | Pin observation |
| --- | --- | --- |
| Storage accept | Destination has stored the offered byte and acknowledge has risen | `ui_in` is the accepted payload while request is high and acknowledge rises |
| Completed handshake | The four-phase transfer has returned to idle | request low and acknowledge low after that accept |

A load byte may be present in instruction memory after storage accept, while the handshake is still incomplete. Execution mode uses completed load handshakes, not storage accepts.

TX acknowledge means storage accept into the TX buffer. It does not mean `pull` has consumed the byte.

### 2.4 Physical timing assumptions requiring later validation

These are assumptions, not measured board numbers. Numerical board-level timing, MTBF, and firmware timeouts remain **Open**.

- Tiny Tapeout pad/mux delay and GPIO rate figures in current competition notes are estimates only.
- Two synchronizer flops are the selected metastability treatment. MTBF is not calculated in this repository.
- Host firmware can hold data and controls for multiple ASIC clocks. The minimum board hold is Open.
- Acknowledge and `rx_valid` are visible to the host only after the registered output, pad delay, and host sample delay.
- Hardening will need CDC constraints or equivalent synchronizer handling. The current tree has no such constraint file.
- STA must not treat unsynchronized GPIO as ordinary 20 ns synchronous inputs.

Simulation may use a 50 MHz clock and non-clock-aligned GPIO changes. That does not prove board timing.

---

## 3. Reset

### 3.1 Shared internal reset

- One shared internal reset serves the shell and the execution engine.
- Assertion is asynchronous and active low.
- Release is synchronous to `clk` after `rst_n` is high.
- During asserted internal reset, the ASIC shall:
  - clear the loader count and return to load mode
  - clear the internal execution enable
  - clear the TX buffer
  - clear the RX buffer valid flag
  - drive `tx_ack` / `load_ack` = 0 and `rx_valid` = 0
  - release all protocol pins
  - abort any incomplete load, TX, or RX handshake
  - set `uo_out[7:0]` to `8'h00`

Instruction memory is cleared by reset. A program does not survive reset. Standalone `LOAD_UART_IMAGE` preload, when enabled, is a simulation-only reset image and is not used by the shell.

### 3.2 Host obligations

While `rst_n` is low, and until the host startup wait has elapsed, the host shall drive:

- `tx_req` / `load_req` = 0
- `rx_ack` = 0

The host shall not assume that a handshake aborted by reset has completed.

### 3.3 Synchronizer fill and idle observations

Resetting synchronizers to 0 must not be treated as proof that the host is idle.

Required post-release rule:

1. After shared internal reset release, the ASIC enters `SYNC_FILL`.
2. In `SYNC_FILL`, the host-control synchronizers shift in genuine external samples of request and `rx_ack`. The fill length is the two-stage synchronizer depth: two rising `clk` edges after release.
3. Reset-initialized zeros in those synchronizers do not count as idle observations.
4. After fill, the ASIC enters `WAIT_IDLE` and counts consecutive cycles in which synchronized request and synchronized `rx_ack` are both low.
5. The ASIC leaves `WAIT_IDLE` only after two consecutive synchronized idle observations.
6. In `SYNC_FILL` and `WAIT_IDLE`, the ASIC accepts no load, TX, or RX completion.
7. If the host leaves either input high, the idle count stays or returns to zero and no phantom byte is captured or consumed.

```mermaid
stateDiagram-v2
  [*] --> Reset: rst_n low
  Reset --> SyncFill: shared synchronized release
  SyncFill --> WaitIdle: two genuine synchronizer samples
  WaitIdle --> LoadIdle: two consecutive synced idle observations
  WaitIdle --> WaitIdle: request or rx_ack still high
  LoadIdle --> Reset: rst_n low
  Run --> Reset: rst_n low
```

### 3.4 Host startup waiting rule

**Simulation assumption, not a board number.** After `rst_n` rises, a simulation host holds request and `rx_ack` low and waits at least 12 `clk` cycles before the first request. That covers shared reset release, two fill clocks, two idle observations, and margin for non-aligned GPIO. The 12-cycle figure is a conservative simulation rule for this 50 MHz bench plan.

**Board-level requirement, still Open.** Firmware must wait until reset release, pad delay, GPIO settle, synchronizer fill, and idle observation have all occurred. The numerical board wait is Open pending supporting evidence. The simulation 12-cycle rule shall not be copied into a datasheet as a measured board requirement.

---

## 4. Program loading

### 4.1 Image format

Preserve the current 66-byte little-endian image:

1. Divider bits 7:0
2. Divider bits 15:8
3. 32 instruction words, low byte first, word 0 through word 31

The 16-bit instruction encoding is preserved. Pin-range rules are in Section 8.

### 4.2 Load handshake

Each image byte uses one four-phase handshake on `load_req` / `load_ack`:

1. Host places the byte on `ui_in[7:0]` and raises `load_req`.
2. ASIC performs storage accept, raises `load_ack`, and increments the stored-byte count.
3. Host drops `load_req`.
4. ASIC drops `load_ack`. The handshake is then complete.

A held `load_req` produces exactly one storage accept. The host shall not raise `load_req` again until `load_ack` is low.

### 4.3 Partial load and automatic execution

- The engine shall not execute instructions while fewer than 66 load handshakes have completed.
- After the 66th storage accept, the ASIC shall keep `load_ack` high until the host drops `load_req`.
- Execution mode shall start only after that 66th handshake has completed: synchronized `load_req = 0` and `load_ack = 0`.
- Byte 66 shall be stored as the high byte of instruction word 31. It shall never enter the TX buffer.
- After completion, the interface is in TX mode. The next request is a TX transaction.
- No additional load request may become TX data. A request that remains high through the 66th accept is still the load request until it falls and the handshake completes.
- Further load writes are not accepted. Reload requires reset.

Starting execution on the clock that stores byte 66, while `load_req` is still high, is forbidden.

### 4.4 Divider start and first tick

On the clock edge that observes completion of the 66th handshake:

- set the internal execution enable
- do not execute an instruction on that edge
- do not capture a TX byte on that edge

On the following rising `clk` edge, divider counting begins from zero.

Thereafter, the first instruction tick follows the programmed divider’s normal timing:

- programmed divider 0 continues to behave as divider 1, matching the current defensive rule
- divider 1: every counting clock is a tick, so the first tick is the first counting edge
- divider `N >= 2`: the first tick occurs after the existing divider/`use_prep` timing, not on the mode-entry edge

```mermaid
stateDiagram-v2
  [*] --> LoadIdle
  LoadIdle --> LoadWaitAck: synced load_req=1 and completed_count<66
  LoadWaitAck --> LoadWaitIdle: storage accept, load_ack=1
  LoadWaitIdle --> LoadIdle: handshake complete, completed_count<66
  LoadWaitIdle --> RunArm: handshake complete, completed_count=66
  RunArm --> CountStart: next clock edge, divider counting begins
  CountStart --> Run: first tick follows divider timing
  LoadIdle --> [*]: reset
```

### 4.5 Load timing

```text
ui_in     ====< B0 >====< B1 >====     < B65 >====
load_req  ______/------\______/------\______/------\______
load_ack  ________/------\________/------\________/------\______
stored    .....^ accept ......^ accept ......^ accept
complete  ........^ ..............^ ..............^
mode      LOAD .............................................| RUN
count     ...................................................| start on next edge
```

Each high or low interval may last many `clk` cycles. The drawing is not to scale.

---

## 5. TX channel

### 5.1 Buffer and acknowledge

After load completion:

- The ASIC has a one-byte TX buffer.
- If the buffer is empty and synchronized `tx_req` is high, the ASIC captures `ui_in[7:0]`, marks the buffer full, and raises `tx_ack`.
- If the buffer is full, the ASIC withholds `tx_ack` and does not overwrite the stored byte.
- `pull` consumes the buffered byte, not a live `ui_in` sample.
- Consumption is exactly once.

`tx_ack` means storage accept into the TX buffer. It does not mean `pull` has executed or that a protocol frame has finished.

### 5.2 Ordering and consecutive bytes

- Bytes are consumed by `pull` in the order they were accepted.
- Consecutive identical byte values are distinct transactions.
- After the host returns `tx_req` low and the ASIC returns `tx_ack` low, a new request may offer the next byte.
- If that next request arrives while the buffer is still full, acknowledge waits until consumption frees the buffer and the new byte is captured.

### 5.3 Consumption event and `din_ready`

Registered `din_ready` is preserved for compatibility. In the current engine it pulses on the clock after a consuming tick.

The internal TX consumption event is equivalent to:

```text
consume = internal_run && tick && take_din
```

Rules:

- Speculative preview must not clear buffer occupancy. Preview may set `take_din` on a non-consuming path; that is not consumption.
- Occupancy clears on actual consumption, on the consuming tick.
- Delayed `din_ready` shall not be the sole clear of TX occupancy.
- A second `pull` on the next divider-1 tick shall not consume the same buffered byte again.
- If the next request is already eligible when occupancy clears, the implementation may take one refill bubble before the next storage accept. At most one such bubble is permitted for that refill.
- Occupancy, `din_valid` presented to `pull`, and consume shall not form a combinational feedback loop. Buffer state presented to the engine is registered.

A pin-only monitor can observe TX storage accept and handshake completion. It cannot directly observe `pull` or `consume`. Those internal events require hierarchical probes or later engine checks.

### 5.4 TX state diagram

```mermaid
stateDiagram-v2
  [*] --> TxIdle
  TxIdle --> TxCapture: synced tx_req=1 and buffer empty
  TxIdle --> TxIdle: synced tx_req=1 and buffer full
  TxCapture --> TxWaitReqLow: storage accept, tx_ack=1
  TxWaitReqLow --> TxIdle: handshake complete
  TxIdle --> TxIdle: consume frees buffer
```

If `tx_req` is already high when the buffer becomes empty, the ASIC may capture after at most one refill bubble. It shall still capture only one byte per request.

### 5.5 TX timing

Accept into an empty buffer:

```text
ui_in    ====< DATA >====
tx_req   ______/---------\______
tx_ack   ___________/---------\______
buffer   empty | full ........| full until consume
```

Backpressure while full:

```text
tx_req   ______/----------------------\______
tx_ack   ____________________/--------\______
buffer   full ........| empty, optional one-cycle bubble, then accept
consume         ^
```

---

## 6. RX channel

### 6.1 Buffering and presentation

- Retain one-byte RX buffering.
- Internal `push` may fill the RX buffer only when the buffer is available.
- The buffer is unavailable while a byte is pending **and** until synchronized `rx_ack` has returned low after that byte’s handshake.
- If the buffer is unavailable, `push` stalls.
- When preparing the next received byte, the ASIC may change `uo_out[7:0]` to that new byte. It shall then hold the new data stable for at least one complete ASIC clock before raising `rx_valid`.
- While `rx_valid = 1`, `uo_out` and `rx_valid` remain stable until the handshake retires the byte.
- Unread data shall not be overwritten.

### 6.2 RX handshake

The chip is the requester:

1. ASIC presents data for at least one complete ASIC clock, then raises `rx_valid`.
2. Host samples `uo_out[7:0]` and raises `rx_ack`.
3. ASIC observes synchronized `rx_ack`, retires the byte, and drops `rx_valid`. This drop does not wait for an instruction tick.
4. Host drops `rx_ack`.
5. The RX buffer remains unavailable until synchronized `rx_ack` is low.
6. Only then may the ASIC prepare and present another byte.

External RX handshake completion is independent of the programmed divider. A later `push` may still complete only on a tick; that is instruction timing, not pin-handshake timing.

### 6.3 Invalid data retention

When `rx_valid = 0`, `uo_out[7:0]` retains the last received byte, except during preparation of the next received byte. During that preparation window, `uo_out` may already show the next byte while `rx_valid` is still low. The host shall not treat `uo_out` as valid unless `rx_valid = 1`.

After reset, before any byte has been received, `uo_out[7:0]` is `8'h00`.

### 6.4 RX state diagram

```mermaid
stateDiagram-v2
  [*] --> RxIdle
  RxIdle --> RxPresent: next byte prepared on uo_out
  RxPresent --> RxValid: data stable for one full clock, rx_valid=1
  RxValid --> RxWaitAckLow: synced rx_ack=1, drop rx_valid
  RxWaitAckLow --> RxIdle: synced rx_ack=0, buffer available
  RxValid --> RxValid: rx_ack still low
```

### 6.5 RX timing

```text
uo_out    ==== last ====< NEXT BYTE held >========< held >====
rx_valid  ____________________/----------------\____________
rx_ack    __________________________/----------\____________
          |<- >= 1 full clk ->|
```

`rx_valid` may rise or fall between ticks. The drawing is not to scale.

A pin-only monitor can observe `rx_valid`, `uo_out`, and `rx_ack`. It cannot directly observe internal `push`.

---

## 7. Bidirectional operation

### 7.1 Independence

TX/load and RX are separate channels. A TX handshake may be in progress while `rx_valid` is high, and an RX handshake may be in progress while `tx_req` is high. After reset startup, the ASIC shall not require one channel to return to idle before the other channel can advance.

Load mode is the exception: before execution starts, RX shall remain idle (`rx_valid = 0`) and TX capture shall be disabled.

### 7.2 Deadlock

The engine can stall on `pull` or on `push`. With one-byte buffers, this host/engine cycle is possible:

1. RX buffer holds an unread byte, so the program is stalled on `push`.
2. TX buffer is already full, so a new `tx_req` is not acknowledged.
3. `pull` cannot run while the program is stalled on `push`.
4. The host is blocked waiting for `tx_ack` and is not servicing `rx_valid`.

Acknowledge-on-accept reduces how often this happens if the TX buffer is empty. It does not remove the cycle above.

### 7.3 Host firmware requirements

Host firmware shall:

- continue to poll and service RX while waiting for TX acknowledge
- not assume that `tx_ack` means the byte has been transmitted on a protocol pin
- apply timeouts to every handshake wait
- on timeout, stop issuing new requests, capture pin state, and recover by reset unless a later recovery sequence is specified

Timeout durations remain **Open**.

### 7.4 Buffering limitations

- One TX byte and one RX byte of elasticity only.
- At most one TX refill bubble is permitted when the next request is already eligible.
- Deeper FIFOs are deferred under DD-012.
- One state machine cannot execute a TX-only and RX-only program at the same time.

---

## 8. ISA compatibility

### 8.1 Preserved items

Preserve:

- 16-bit instruction width
- opcode, delay, op-a, and op-b field positions
- 32-word instruction memory
- 66-byte load image
- current execution classes: instant, scheduling, stall, preview, and tick-only pin sampling
- `out` shifting bit 0 of `osr` onto protocol pin 0
- `set x` immediate range 0–31

### 8.2 Four physical pins and assembler rules

Physically accessible protocol pins are 0–3. During the later RTL migration, internal `pins` and `pindirs` become four bits.

The assembler shall reject:

- pin indexes greater than 3
- `set pins` immediates greater than 15
- `set pindirs` immediates greater than 15

`set x` remains 0–31. Jump addresses remain 0–31.

These assembler and model rules are implemented in the H6 working tree.

### 8.3 Hardware behavior for raw invalid encodings

Raw machine words can still contain out-of-range pin fields. Hardware behavior is:

| Encoding | Hardware behavior |
| --- | --- |
| `set pin` / `set pindir` index `> 3` | No pin or direction change. The instruction remains scheduling and still applies its delay. |
| `in pin N` with `N > 3` | Sample 0 and shift that 0 into `isr`. Delay still applies. |
| `wait` pin `> 3` | Input evaluates as low. `wait 0` therefore succeeds; `wait 1` stalls. |
| `jmp pin` index `> 3` | Condition evaluates as low, so `pc <= pc + 1`. |
| `set pins` / `set pindirs` | Use the lower four bits of the immediate. |
| `set x` | Unchanged, immediate 0–31. |

The H6 RTL and tick model implement this table. Historical five-bit RTL treated indexes `> 4` as invalid and wrote 5-bit pin masks.

### 8.4 Later migration impact

Necessary later changes, not part of H1A:

- assembler pin-range and mask checks
- tick-model pin sampling and updates
- `pio_sm` four-bit pin registers and decode bounds
- shell pad mux, synchronizer width, `uio_out`, and `uio_oe`
- tests that use pin 4 or `pindirs` bit 4
- datasheet and ISA pin tables

H6 implements those migration items in the current working tree. UART transmit on protocol pin 0 remains on `uio[2]`.

### 8.5 Execution semantics

Preserve current execution semantics except where four-pin behavior above replaces a former pin-4 operation. Do not change divider, delay, `pull`, `push`, or preview behavior as part of the host-interface work unless a handshake requirement forces a localized port change.

---

## 9. Combined interface state

```mermaid
stateDiagram-v2
  [*] --> Reset
  Reset --> SyncFill: shared synchronized release
  SyncFill --> WaitIdle: synchronizers filled
  WaitIdle --> Load: two genuine idle observations
  Load --> Load: completed byte handshake, count<66
  Load --> RunArm: 66th handshake complete
  RunArm --> Run: next edge starts divider counting
  Run --> Run: TX and RX channels operate independently
  Load --> Reset: rst_n low
  Run --> Reset: rst_n low
  WaitIdle --> Reset: rst_n low
```

TX and RX substates in `Run` are the diagrams in Sections 5 and 6.

---

## 10. Verification requirements

No item in this section is claimed as already run for this host interface. H1A adds helper infrastructure only. The current RTL is not required to pass this protocol.

### 10.1 RTL simulation, directed

Reset:

- assertion in load, TX, RX, and protocol execution
- release with idle host inputs
- release with request held high
- release with `rx_ack` held high
- reset-initialized synchronizer zeros do not count as idle
- protocol pins released during reset
- `uo_out = 0`, `tx_ack = 0`, `rx_valid = 0` after reset
- simulation host waits the conservative startup interval

Loading:

- 66 four-phase writes of a program image
- storage accept distinguished from handshake completion
- held request produces one write
- no execution before the 66th handshake completes
- divider counting starts on the following edge
- first tick follows divider 1 and divider ≥ 2 timing
- byte 66 is not delivered to `pull`
- a still-high request after the 66th accept is not TX data
- first post-completion request is TX
- reload without reset is impossible

TX:

- empty-buffer accept and acknowledge
- full-buffer backpressure
- consecutive identical bytes
- prolonged `tx_req`
- divider 1 consume and refill, including at most one bubble
- speculative preview does not clear occupancy
- registered `din_ready` may still pulse one clock later

RX:

- data stable for at least one complete clock before `rx_valid`
- data held until handshake completion
- no overwrite while the buffer is unavailable
- `rx_valid` falls after synchronized `rx_ack`, including divider 434
- buffer remains unavailable until synchronized `rx_ack` returns low
- last byte retained while invalid, except during preparation of the next byte

ISA / pins:

- assembler rejects pin `> 3` and masks `> 15`
- raw invalid encodings follow Section 8.3
- shell keeps `LOAD_UART_IMAGE = 0`
- standalone benches may still use `LOAD_UART_IMAGE = 1`

Concurrency and backpressure:

- overlapped TX and RX handshakes
- TX accept while the engine is stalled on `push` and the TX buffer is empty
- documented deadlock sequence if RX is ignored and the TX buffer is full

CDC-oriented RTL tests:

- request and `rx_ack` changing away from the sampling edge
- data held across the synchronizer latency

### 10.2 Assertions and conservation properties

- At most one load storage accept per load request.
- Completed load count never exceeds 66.
- Execution enable implies 66 completed load handshakes.
- TX occupancy clears only on `internal_run && tick && take_din`.
- A TX byte is consumed at most once.
- RX valid implies `uo_out` equals the presented RX byte and has been stable for one full clock.
- RX buffer is not reused until synchronized `rx_ack` is low.
- `tx_ack` and `rx_valid` are low in reset.
- After reset release, no capture occurs before fill and two genuine idle observations.
- Pin-visible conservation: accepted TX bytes = completed TX handshakes, with at most one outstanding accept.
- Internal consume counts are checked only with hierarchical probes or engine benches, not by a pin-only monitor.

### 10.3 Randomized testing

After directed tests pass:

- random legal four-phase delays on TX and RX
- random request hold times
- random divider values, including 1
- random reset insertion between handshake phases
- random simultaneous TX/RX traffic against a scoreboard
- log seeds and require replay

### 10.4 Mutation testing

On scratch copies only, not on `src/`:

- start execution on the 66th storage accept
- allow a held 66th request to become TX data
- clear TX occupancy from delayed `din_ready` only
- count reset synchronizer zeros as idle
- drop `rx_valid` only on a tick
- raise `rx_valid` in the same cycle that `uo_out` changes
- acknowledge TX while the buffer is full

### 10.5 RTL simulation versus physical verification

RTL simulation can show four-phase sequencing, conservation, reset abort, fill-and-idle startup, divider-independent RX pin handshake, and pipeline preservation.

RTL simulation cannot show MTBF, pad and GPIO setup/hold, synchronizer placement, recovery/removal, 20 ns post-route timing, or gate-level CDC under real delays. Those items remain Open.

Current H1A baseline measurements apply only to the existing pin-input tree. They are not evidence for this specification.

---

## 11. Remaining open items

Selected direction has closed the H0 pin-count, invalid-encoding, consume-event, shared-reset, idle-observe, and execution-entry questions for later implementation. These items remain Open:

1. Numerical board-level GPIO and pad timing.
2. MTBF of the two-stage synchronizers.
3. Firmware handshake timeout values.
4. Board-level host startup wait, as distinct from the 12-cycle simulation rule.
5. Whether a later throughput measurement reopens DD-012.

H1A does not implement this interface. RTL work remains a later task.
