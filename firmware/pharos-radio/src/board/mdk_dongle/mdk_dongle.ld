/* Anwendung hinter MBR + S132 5.1.0 (endet bei 0x23000), Bootloader ab 0xF4000. SoftDevice wird nicht benutzt. */
SEARCH_DIR(.)
MEMORY
{
  FLASH (rx) : ORIGIN = 0x23000, LENGTH = 0xE0000 - 0x23000
  RAM (rwx) : ORIGIN = 0x20002000, LENGTH = 0x20040000 - 0x20002000 - 0x400
}
INCLUDE "nrf_common.ld"
