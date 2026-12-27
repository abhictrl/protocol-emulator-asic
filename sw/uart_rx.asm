; UART 8-N-1 receiver for the pin engine.
; 50 MHz system clock. Protocol pin 0 is uio[2] and stays an input.
; Idle level is high. Frames are LSB first: start, eight data bits, stop.
;
; One UART bit is 31 instruction ticks. The programmed divider sets baud:
;   divider 14  -> 115200 baud
;   divider 28  -> 57600 baud
;   divider 168 -> 9600 baud
; A scheduling instruction with delay N occupies 1+N ticks, so [14] is a
; 15-tick half-bit wait and [30] is a 31-tick full-bit wait.
;
; After a falling start edge is observed, tick 0 is start detection.
; The half-bit wait ends at tick 15, where the start bit is sampled again.
; Data bits are sampled at ticks 46, 77, 108, 139, 170, 201, 232 and 263.
; The stop bit is sampled at tick 294. A valid stop may push on that tick.
;
; `in` shifts each sample into ISR bit 7. After eight LSB-first samples the
; first data bit is in ISR bit 0, so `push` publishes the received byte.
; A high pin at start validation is treated as a false start. A low pin at
; stop validation discards the frame. Neither case publishes a byte.

arm:
    wait 1 pin 0            ; require idle or stop high before looking for start
    wait 0 pin 0            ; stall until the start bit pulls the line low
    set pindirs, 0 [14]     ; keep every protocol pin released; wait 15 ticks
    jmp pin 0, arm          ; start still low? otherwise reject this pulse
    set pindirs, 0 [30]     ; wait one full bit from start midpoint to D0
    set x, 7                ; seven later data bits remain after the first sample

bits:
    in pin 0 [30]           ; sample the current data bit and wait one bit
    jmp x--, bits           ; eight samples total, then fall through
    jmp pin 0, valid        ; stop midpoint high: accept the frame
    jmp arm                 ; framing error: discard ISR and rearm

valid:
    push                    ; publish ISR; stall here while RX storage is full
    jmp arm                 ; look for the next start edge
