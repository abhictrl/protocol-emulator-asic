; PS/2 device-to-host receiver for the pin engine.
; 50 MHz system clock. Divider 250. One instruction tick is 5 us.
;
; Protocol pins:
;   pin 0 / uio[2] = DATA, sampled as an input
;   pin 1 / uio[3] = CLK, sampled as an input and inhibited open-drain
;   pins 2 and 3 remain released
;
; Pin 1 output value is never written. Reset initializes pins to 0001, so
; pin 1 is already 0. Enabling pin 1 output therefore drives CLK LOW.
; Releasing pin 1 output lets the external pull-up raise CLK. The firmware
; never drives DATA and never drives CLK HIGH.
;
; Device-to-host frames are eleven bits, LSB first:
;   start 0, eight data bits, odd parity, stop 1.
; DATA is qualified after each CLK falling edge. A valid frame publishes
; exactly one original payload byte with PUSH. Invalid start, parity or
; stop publishes nothing. All parity validation is performed here.
; The host supplies no runtime TX bytes.
;
; Running parity is tracked by path, not by a stored parity bit:
;   even path: an even number of 1 data bits has been seen so far
;   odd path:  an odd number of 1 data bits has been seen so far
; After eight data bits, odd parity requires the received parity bit to
; restore an odd total. The payload itself is assembled only by IN.

wait_idle_clk:
    wait 1 pin 1            ; 0: qualify CLK HIGH before looking for a fall
    wait 0 pin 1            ; 1: stall until the device pulls CLK LOW
    jmp pin 0, bad_start    ; 2: start bit must be LOW; HIGH is invalid
    set x, 8                ; 3: eight data bits remain; zero 1-bits is even

even_data:
    wait 1 pin 1            ; 4: even-parity path, wait CLK HIGH
    wait 0 pin 1            ; 5: wait CLK LOW for the next data bit
    jmp x==0, even_parity   ; 6: eight samples done, check even-path parity
    in pin 0                ; 7: shift DATA into ISR; LSB arrives first
    jmp pin 0, odd_count    ; 8: DATA HIGH flips even to odd
even_count:
    jmp x--, even_data      ; 9: DATA LOW keeps even parity; count this bit

odd_data:
    wait 1 pin 1            ; 10: odd-parity path, wait CLK HIGH
    wait 0 pin 1            ; 11: wait CLK LOW for the next data bit
    jmp x==0, odd_parity    ; 12: eight samples done, check odd-path parity
    in pin 0                ; 13: shift DATA into ISR
    jmp pin 0, even_count   ; 14: DATA HIGH flips odd to even
odd_count:
    jmp x--, odd_data       ; 15: DATA LOW keeps odd parity; count this bit

even_parity:
    jmp pin 0, check_stop   ; 16: even data parity requires received parity HIGH
    jmp drain               ; 17: parity LOW is invalid; drain the stop clock

odd_parity:
    jmp pin 0, drain        ; 18: odd data parity requires received parity LOW
                            ;     parity LOW falls through to stop handling

check_stop:
    wait 1 pin 1            ; 19: wait CLK HIGH after the parity bit
    wait 0 pin 1            ; 20: wait CLK LOW of the stop bit
    jmp pin 0, accept       ; 21: stop bit must be HIGH
    jmp wait_idle_clk       ; 22: stop LOW is invalid; publish nothing

accept:
    set pindir 1, 1 [31]    ; 23: drive CLK LOW for 32 ticks = 160 us
    push                    ; 24: publish the original payload; stall if RX full
    set pindir 1, 0         ; 25: release CLK; do not drive HIGH
    jmp wait_idle_clk       ; 26: wait for the next device frame

bad_start:
    set x, 9                ; 27: start already consumed; ten clocks remain

drain:
    wait 1 pin 1            ; 28: shared drain; invalid parity enters with X=0
    wait 0 pin 1            ; 29: consume one remaining CLK LOW
    jmp x--, drain          ; 30: repeat while clocks remain
    jmp wait_idle_clk       ; 31: recover without publishing
