; SPI Mode 0 controller for the pin engine.
; 50 MHz system clock, divider 2, instruction tick 40 ns.
; Protocol pins:
;   pin 0 / uio[2] = MOSI output
;   pin 1 / uio[3] = SCLK output
;   pin 2 / uio[4] = CS# output, active low
;   pin 3 / uio[5] = MISO input
; Initialization idle pins are 0b0100: CS# high, SCLK low, MOSI low.
; Between transactions CS# stays high and SCLK stays low, while MOSI
; retains the final transmitted bit. Both 0b0100 and 0b0101 are valid
; intertransaction states. Output enables are 0b0111. MISO is never driven.
;
; Canonical delays below are the 2.5 MHz schedule:
;   five ticks per SCLK half-period, ten ticks per bit.
; A scheduling instruction with delay N occupies 1+N ticks.
; The 1.25 MHz image uses the same instructions with longer delays.
;
; Host TX/RX bytes are raw engine order. Logical SPI is MSB first, so
; software reverses each byte before pull and after push.
; pull stalls only while CS# is high. push stalls only after CS# returns
; high. An active eight-bit transfer does not wait for the host.

    set pins, 4             ; idle values before any protocol pin is driven
    set pindirs, 7          ; drive MOSI, SCLK and CS#; leave MISO released

wait_tx:
    pull                    ; stall here only while CS# is inactive
    set x, 7                ; eight bits; jmp x-- repeats seven times
    set pin 2, 0            ; assert CS#; first MISO bit may now be prepared

bits:
    out [3]                 ; present the next MOSI bit; four ticks total
    set pin 1, 1            ; rising SCLK; peripheral samples MOSI
    in pin 3 [3]            ; sample synchronized MISO one tick after rise
    set pin 1, 0            ; falling SCLK; peripheral may launch the next MISO
    jmp x--, bits           ; previewed; no extra bit delay

    set pin 2, 0 [3]        ; keep CS# low for the final hold; MOSI unchanged
    set pin 2, 1 [4]        ; deassert CS# and hold CS# high for five ticks
    push                    ; publish ISR; stall here only while CS# is inactive
    jmp wait_tx             ; next independent single-byte transaction
