; I2C write controller for the pin engine.
; 50 MHz system clock. Canonical delays below are the 100 kHz schedule:
;   divider 10, instruction tick 200 ns, SCL LOW 25 ticks, SCL HIGH 25 ticks.
; The 400 kHz image uses the same instructions with shorter delays and divider 5.
;
; Protocol pins:
;   pin 0 / uio[2] = auxiliary shifted-data output from OUT
;   pin 1 / uio[3] = SDA, open-drain
;   pin 2 / uio[4] = SCL, open-drain
;   pin 3 / uio[5] = auxiliary address/data phase indicator
; Pins 0 and 3 are firmware-owned observation outputs and need no external connection.
; SDA and SCL pin values stay 0. Drive low by enabling the output; release by
; disabling the output so the external pull-up can raise the line.
;
; Host contract, one transaction:
;   TX byte 1 = reverse8((address << 1) | 0)
;   TX byte 2 = reverse8(payload)
;   RX status [7:6] = 00 ACK/ACK, 10 data NACK, 11 address NACK
; Both TX bytes are consumed even when the target NACKs the address.
;
; After word 31 the program counter wraps to 0. No reload is required.

    set pins, 0             ; SDA/SCL values remain 0; pin 3 = address phase
    set pindirs, 9          ; drive pins 0 and 3; release SDA and SCL

wait_addr:
    pull                    ; stall here while the bus is idle until the address byte
    set x, 7                ; eight bits; jmp x-- repeats seven times
    set pindir 1, 1 [21]    ; START: SDA low while SCL remains released
    set pindir 2, 1 [2]     ; SCL low; first data hold is four ticks after this fall

bits:
    out                     ; shift OSR bit 0 onto pin 0
    jmp pin 0, send_one     ; pin 0 is driven, so JMP PIN reads the shifted bit
    set pindir 1, 1 [20]    ; logical 0: drive SDA low for the rest of SCL LOW
    jmp scl_rise
send_one:
    set pindir 1, 0 [20]    ; logical 1: release SDA for the rest of SCL LOW
scl_rise:
    set pindir 2, 0 [24]    ; release SCL for the HIGH interval
    set pindir 2, 1 [2]     ; drive SCL low and hold SDA for four ticks
    jmp x--, bits

    set pindir 1, 0 [21]    ; release SDA for ACK and finish the post-byte LOW
    set pindir 2, 0 [23]    ; ACK clock HIGH; IN and the pin branches complete it
    in pin 1                ; sample synchronized SDA while SCL is still HIGH
    jmp pin 3, finish_ack   ; data phase always ends after the data ACK clock
    jmp pin 1, finish_ack   ; address NACK: SDA still HIGH, target has not released
    set pindir 2, 1 [1]     ; address ACK: drive SCL low
    set pin 3, 1            ; enter data phase
    pull                    ; stall here with SCL low until the payload byte
    set x, 7
    jmp bits

finish_ack:
    set pindir 2, 1 [1]     ; finish the ACK clock
    set pindir 1, 1 [22]    ; drive SDA low and complete the pre-STOP LOW
    set pindir 2, 0 [25]    ; release SCL; SDA remains low for STOP setup
    set pindir 1, 0 [28]    ; STOP: release SDA while SCL is HIGH
    jmp pin 3, publish      ; data-phase STOP already has both ACK samples
    pull                    ; address NACK: consume the unused payload
    in pin 1                ; sample the idle HIGH SDA so status[7:6] = 11
publish:
    push                    ; publish ISR; stall here only while RX is occupied
                            ; PC wraps from 31 to 0
