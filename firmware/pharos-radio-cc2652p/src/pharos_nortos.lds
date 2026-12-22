/* Pharos-Funkstick CC2652P (ZBDongle-P) mit TI-NoRTOS-Start (kernel/nortos/startup): Symbole _stack_end,
 * __data_load__/__data_start__/__data_end__, __bss_start__/__bss_end__, __init_array_*; RAM-Vektortabelle .ramVecs
 * (driverlib IntRegister, 256-Byte-Ausrichtung). CCFG am Ende des Flash (ROM-Bootloader bleibt an). */
ENTRY(resetISR)
MEMORY
{
    FLASH (RX)      : ORIGIN = 0x00000000, LENGTH = 0x00057FA8
    FLASH_CCFG (RX) : ORIGIN = 0x00057FA8, LENGTH = 0x00000058
    SRAM (RWX)      : ORIGIN = 0x20000000, LENGTH = 0x00014000
}
SECTIONS
{
    .resetVecs : { KEEP(*(.resetVecs)) } > FLASH
    .text : { *(.text*) *(.rodata*) . = ALIGN(4); } > FLASH
    .ARM.exidx : { *(.ARM.exidx* .gnu.linkonce.armexidx.*) } > FLASH
    .init_array : { __init_array_start = .; KEEP(*(SORT(.init_array.*))) KEEP(*(.init_array*)) __init_array_end = .; } > FLASH
    .ramVecs (NOLOAD) : ALIGN(256) { *(.ramVecs) } > SRAM
    .data : ALIGN(4) { __data_start__ = .; *(.data*) . = ALIGN(4); __data_end__ = .; } > SRAM AT > FLASH
    __data_load__ = LOADADDR(.data);
    .bss (NOLOAD) : ALIGN(4) { __bss_start__ = .; *(.bss*) *(COMMON) . = ALIGN(4); __bss_end__ = .; } > SRAM
    .stack (NOLOAD) : ALIGN(8) { _stack = .; . = . + 0x1000; _stack_end = .; } > SRAM
    .ccfg : { KEEP(*(.ccfg)) } > FLASH_CCFG
    /DISCARD/ : { *(.ARM.attributes) }
}
