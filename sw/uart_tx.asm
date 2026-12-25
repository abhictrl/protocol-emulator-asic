    set pindirs, 1
loop:
    pull
    set pins, 0
    set x, 7
bit:
    out
    jmp x--, bit
    set pins, 1
    jmp loop
