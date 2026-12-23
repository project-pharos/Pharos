# Third-party notices

Pharos is under the PolyForm Noncommercial License 1.0.0 with an additional
permission (see `LICENSE`). The Python code and the web interface need nothing
beyond the Python standard library and `pyserial` (BSD-3-Clause), which is
installed as a package dependency and not bundled.

## Stick firmware (`firmware/`)

Our own sources of the Makerdiary stick firmware (`firmware/pharos-radio`) are
GPL-3.0, see the `LICENSE` there; those of the CC2652P firmware are under the
same licence as Pharos. The two firmware
images that ship ready-built contain code of other projects. Their notices are
in `LICENSES/` and travel with every copy of the images:

| Image | Contains | Notices |
|---|---|---|
| `firmware/pharos-radio-cc2652p/pharos_radio_cc2652p.bin` | RF driver, NoRTOS and DriverLib from the TI SimpleLink Low Power F2 SDK 8.33.00.16, BSD-3-Clause | [TI file notices](LICENSES/TI-SimpleLink-BSD-notices.txt) |
| `firmware/pharos-radio/pharos_radio_mdk.uf2` | TinyUSB 0.17.0, MIT; Nordic nrfx and MDK, BSD-3-Clause; Arm CMSIS, Apache-2.0 | [TinyUSB](LICENSES/TinyUSB-MIT.txt), [Nordic](LICENSES/Nordic-nrfx-BSD-3-Clause.txt), [Nordic and Arm source files](LICENSES/Nordic-ARM-source-notices.txt), [Arm CMSIS](LICENSES/ARM-CMSIS-Apache-2.0.txt) |
| both | C runtime of the compiler: newlib and libgcc | [newlib](LICENSES/Newlib-COPYING.txt), [GCC runtime library exception](LICENSES/GCC-RUNTIME-EXCEPTION-3.1.txt) |

The exact source revisions are pinned in the `build.sh` next to each image.
The nRF image contains neither the bootloader nor a SoftDevice; both stay on
the stick. Parts of the TI SDK that the build does not use are not part of the
image.

The Debian package installs `LICENSE`, this file and `LICENSES/` to
`/opt/pharos/`; the Raspberry Pi image contains that package. The container image
has them in the same place. It is based on Debian and contains Python and
`pyserial` as Debian packages; their licences are in `/usr/share/doc/*/copyright`.
