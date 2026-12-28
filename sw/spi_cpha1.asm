; SPI CPHA=1 controller family for the pin engine.
; Canonical source is Mode 1: CPOL=0, CPHA=1, 2.5 MHz.
; Mode 3 uses the same schedule with inverted SCLK polarity.
; 50 MHz system clock, divider 2, instruction tick 40 ns.
; Protocol pins:
;   pin 0 / uio[2] = MOSI output
;   pin 1 / uio[3] = SCLK output
;   pin 2 / uio[4] = CS# output, active low
;   pin 3 / uio[5] = MISO input
; Initialization idle pins are 0b0100: CS# high, SCLK low, MOSI low.
; Between transactions CS# stays high and SCLK stays at CPOL, while MOSI
; retains the final transmitted bit. Output enables are 0b0111.
;
; Relative to CS# assertion at tick 0, H=5:
;   leading edge at H, MOSI at H+1, trailing edge at 2H, in at 2H+1.
; A scheduling instruction with delay N occupies 1+N ticks.
; Frequency and CPOL selection rewrite only verified delay and polarity sites.

    set pins, 4             ; idle values before any protocol pin is driven
    set pindirs, 7          ; drive MOSI, SCLK and CS#; leave MISO released

wait_tx:
    pull                    ; stall here only while CS# is inactive
    set x, 7                ; eight bits; jmp x-- repeats seven times
    set pin 2, 0 [4]        ; assert CS# and hold idle SCLK for H ticks

bits:
    set pin 1, 1            ; leading edge; CPHA=1 peripheral launches MISO
    out [3]                 ; present MOSI one tick after the leading edge
    set pin 1, 0            ; trailing edge; peripheral samples MOSI
    in pin 3 [3]            ; sample synchronized MISO one tick after trailing
    jmp x--, bits           ; previewed; no extra bit delay

    set pin 2, 1 [4]        ; deassert CS# and hold CS# high for H ticks
    push                    ; publish ISR; stall here only while CS# is inactive
    jmp wait_tx             ; next independent single-byte transaction
