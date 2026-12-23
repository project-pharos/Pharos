/* Anwendung hinter dem Gecko-Bootloader (24 KiB). Die ersten 4 Byte RAM gehoeren der Uebergabe an den Bootloader. */
MEMORY {
  FLASH (rx)  : ORIGIN = 0x08006000, LENGTH = 0x40000
  RAM   (rwx) : ORIGIN = 0x20000000, LENGTH = 0x40000
}
ENTRY(Reset_Handler)
SECTIONS {
  .reset_cause (NOLOAD) : { __reset_cause__ = .; . += 8; } > RAM
  .vectors : { KEEP(*(.vectors)) } > FLASH
  .text : { *(.text*) *(text_*) KEEP(*(.init)) KEEP(*(.fini)) *(.rodata*) *(.eh_frame*) . = ALIGN(4); } > FLASH
  .ARM.exidx : { __exidx_start = .; *(.ARM.exidx* .gnu.linkonce.armexidx.*) __exidx_end = .; } > FLASH
  .copy.table : { . = ALIGN(4); __copy_table_start__ = .;
    LONG(LOADADDR(.data)) LONG(ADDR(.data)) LONG(SIZEOF(.data) / 4)
    __copy_table_end__ = .; } > FLASH
  .zero.table : { . = ALIGN(4); __zero_table_start__ = .;
    LONG(ADDR(.bss)) LONG(SIZEOF(.bss) / 4)
    __zero_table_end__ = .; } > FLASH

  .data : ALIGN(4) { __data_start__ = .; *(vtable) *(.data*) . = ALIGN(4); __data_end__ = .; } > RAM AT > FLASH
  __etext = LOADADDR(.data);
  .ramfuncs : ALIGN(4) { __ramfuncs_start__ = .; *(.ram) *(text_application_ram*) *(.ramfunc*) . = ALIGN(4); __ramfuncs_end__ = .; } > RAM AT > FLASH
  __lma_ramfuncs_start__ = LOADADDR(.ramfuncs);
  __lma_ramfuncs_end__ = LOADADDR(.ramfuncs) + SIZEOF(.ramfuncs);
  __image_end__ = __lma_ramfuncs_end__;
  .bss (NOLOAD) : ALIGN(8) { __bss_start__ = .; *(.bss*) *(COMMON) . = ALIGN(4); __bss_end__ = .; } > RAM
  .heap (NOLOAD) : ALIGN(8) { __HeapBase = .; end = .; KEEP(*(.heap*)) __HeapLimit = .; } > RAM
  .stack (ORIGIN(RAM) + LENGTH(RAM) - 0x4000) (NOLOAD) : { __StackLimit = .; KEEP(*(.stack*)) . = 0x4000; __StackTop = .; } > RAM
  PROVIDE(__stack = __StackTop);
}
