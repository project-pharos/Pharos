# The module network

This document describes the radio network of the modules as Pharos speaks it. The
code that implements it is `src/pharos/wire` (formats) and `src/pharos/air`
(behaviour over time). Field names here are the names used in the code.

Unless noted, values inside a packet are big-endian and values in the radio
frame header are little-endian.

## 1. Radio

IEEE 802.15.4 on 2.4 GHz, channels 11 to 26, 250 kbit/s. Every frame is a
802.15.4 data frame and ends with the standard 16 bit frame check.

A network is identified by three values, called its *identity* in Pharos:

| Value | Size | Note |
|-------|------|------|
| channel | 11..26 | |
| network id | 16 bit | the PAN id of the frames; `0x0000`, `0xFFFF` and `0x4321` are not usable |
| key | 16 bytes | AES-128 |

Modules that belong to no network use the network id `0x4321` to look for one.

## 2. Frames (`wire/mac.py`)

```
control(2) seq(1) [dst PAN(2) dst(2|8)] [src PAN(2)] [src(2|8)] [counter(4) key index(1)] body [tag(4)] check(2)
```

A long (8 byte) destination is not a hardware address. It carries four routing
values of 16 bit each:

| Field | Meaning |
|-------|---------|
| `dest` | tree address of the final receiver, or a group address |
| `origin` | tree address of the sender |
| `relay` | tree address of the next node on the way, 0 if none |
| `short_id` | permanent short id of the sender |

Protected frames are sealed with AES-128 in CCM mode with a 4 byte tag. The
header up to and including the key index is authenticated, the body is
encrypted. The 13 byte nonce is the source address (8 bytes), the frame counter
(4 bytes) and the key index. `wire/ccm.py` contains the cipher; it is checked
against the published AES and CCM test vectors in `tests/test_wire.py`.

## 3. Time

The network runs on a common clock of slots.

| Unit | Length |
|------|--------|
| slot | 5 ms |
| block | 800 slots (4 s) |
| minute | 12 000 slots |
| cycle | 16 minutes = 192 000 slots |

Every node that can have children sends a beacon once per block in a slot of
its own. The beacon carries the position in the cycle, so a receiver that hears
one beacon knows the clock. Data slots follow the beacon slots.

## 4. Routing tree (`wire/tree.py`)

The coordinator is the root with address 1. `fanout[d]` is the number of
children a node of depth `d` may have; the usual tree is `12, 2, 2, 1`.
Addresses are handed out depth first, so every node owns a contiguous range:
itself, followed by the ranges of its children. The next hop towards an address
therefore follows from the address alone.

Besides its tree address, which changes whenever a module picks another parent,
every module has a permanent **short id** (2..1023) that the coordinator
assigned when the module was first admitted.

## 5. Packets (`wire/packets.py`)

The first two bytes of a frame body name the packet.

| Kind | Packet |
|------|--------|
| 1 | join request |
| 2 | join reply |
| 3 | beacon |
| 7 | data |

### Beacon (68 bytes)

| Offset | Field |
|--------|-------|
| 3 | depth (5 bits), upper two bits of the minute, long-cycle flag |
| 5 | path quality: weakest link between sender and coordinator |
| 6 | number of children |
| 8 | tree address of the sender |
| 10 | slot within the minute |
| 12 | a 32 bit word: lower two bits of the minute, star blocks, report rate, admission threshold |
| 16 | network id |
| 18 | epoch; changes when the coordinator restarts |
| 19 | admission floor |
| 20 | mode bits, see below |
| 25 | service bits |
| 28 | maintenance command (Pharos always sends 0) |
| 32 | alert bits (Pharos always sends 0) |
| 36 | up to eight child tags: the last 16 bits of the serial numbers of the children |
| 52 | fanout of the tree, 8 bytes |
| 63 | contention slots at the end of a block |
| 64 | 16 bit check over the first 64 bytes |

Mode bits:

| Bit | Meaning |
|-----|---------|
| `0x80` | always set by a coordinator |
| `0x40` | the network is open for new modules (search) |
| `0x10` | modules may produce power; cleared means: switch the output off |
| `0x08` | children must find themselves in the child tags |

An older gateway (`G8.59`) sends its beacons with kind 2 instead of 3. Layout and
check are the same, and the modules below it send kind 3. Pharos understands both
and sends kind 3.

The beacon contains bytes whose meaning Pharos does not know. When Pharos
continues an existing network it keeps those bytes as it heard them
(`Beacon.base`) and changes only the fields above.

### Joining

A module asks the node it wants as parent with a **join request** (serial
number, wanted parent, its short id). The coordinator answers with a **join
reply**: the position among the children of that parent, the network id and a
check value over the key, so the module can tell whether it holds the right
key. Pharos only ever accepts; it never sends a refusal. The byte behind the
status is not looked at by modules; Pharos sends 0 there.

Observed on a plant with 22 modules: without beacons the modules stop reporting
within a minute. When the stick took over a running network, all of them kept
their addresses and went on reporting. When it started to send after seven
minutes without any network, the first module joined after 20 seconds and all 22
reported after two minutes. No search was needed.

Observed on one new module (generation `0x41`, `H9.0012`) on a bench supply:
about ten seconds after the last beacon it switched its output off by itself.
Three minutes later the beacons came back, and its output rose about three
seconds after that. So a plant produces nothing while its radio network is down,
unless its modules are set to stay on (see "Behaviour without a network").

Every node hands out the seats below it by itself; the coordinator only decides
about its direct children. A network that forms anew can therefore leave a module
without a seat when the branches it can reach are full. The gateway of that plant
reached only two or three modules directly. After it had been silent and formed
its network again, two of the 22 modules found no seat within 20 minutes, in a
second try three within seven minutes. When the stick took over, it had those
three back in 75 seconds.

A module obeys the power bit of the beacons it hears even when it has no seat, but it sends no
measurements then. Seen on a plant with nine modules and a gateway `G8.59`: the gateway had been started
again the evening before and no host had asked it for anything since. In daylight its beacons were
complete, it listed all nine modules as joined and confirmed every command, and switching off showed at
the inverter. Yet not one entry arrived, on the air no report was heard, and no module answered a text
command. Asking the gateway for up to 50 seconds and switching off and on changed nothing. When the
stick took over the same network, it answered ten join requests and all nine modules reported within
88 seconds. Why the gateway had not seated them is not known; that no host was asking it while the
modules woke up is one guess, that it had been silenced and started again the day before another. So
neither the module list of a gateway nor a reaction to the power bit proves that a module is connected.

### Data packets

```
kind(2)=7 spare(2) sender(2) opcode(2) size(1) seq(1) quality(1) tail(1) body
```

| Opcode | Body |
|--------|------|
| `0x06` | text command to a module |
| `0x07` | reply to a text command |
| `0x0F` | search request: a module without network asks for one |
| `0x10` | search grant: short id, network id, channel and key for that module |
| `0x14` | measurement report |
| `0x15` | search confirmation |

Pharos addresses two text commands to modules. `Version` tells the hardware
generation, which is needed for the current scale (see below). `Smrt` reads or
changes what a module does when the network disappears.

### Behaviour without a network (`wire/loss.py`)

A module that hears no coordinator any more either switches its output off or
stays on. It keeps this setting itself. Asked with `Smrt` it answers with 16
fields separated by spaces:

```
!Smrt 0000 0000 0000 0000 0000 0000 0000 0000 0000 S 01 0000 0000 0000 00
```

| Field (from 0) | Meaning |
|----------------|---------|
| 10 | `S`: the settings are saved, `N`: not (yet) |
| 11 | `00`: switches off without a network, `01`: stays on |

The other fields are different settings, which Pharos neither uses nor changes.
`Smrt_........S0001....` sets the value to 1, `Smrt_........S0000....` to 0; a
dot leaves the value at its place alone.

The answers and a command `Smrt_........S0001...0000` were recorded on a plant
with 22 modules while its previous controller ran it. After the command many
modules went on answering `N`, for reasons unknown. Pharos therefore repeats a
change only a few times, at growing intervals.

Measured on one module (generation `0x41`, `H9.0012`) on a bench supply of 30 V,
with a meter at its output and nothing else connected:

| Setting | Beacons end while the module is | Output |
|---------|---------------------------------|--------|
| `00` | on | 0 V after ten to twelve seconds |
| `01` | on | still 30 V after about 15 minutes |
| `01` | off, by the power bit | still 0 V after about six minutes |

So with `01` the module stays as it was told last. The power bit switched it off
and on with either setting. It came with `00` and answered `S` within seconds
after both changes.

### Measurement report (`wire/measure.py`)

A module measures every two seconds and reports about every four. A report
repeats the last six measurements, so a lost frame costs nothing; the receiver
drops the repeats.

The usual form (`5`):

```
form(1)=5 flags(1) extra(2) link(1) 6 x entry(10) [powerline(1)]
entry: second(1) status(2) duty(1) state(1) then 40 bits: vin(12) minute(4) vout(12) iin(12)
```

`second` is the second of the minute; `0xFF` marks an unused entry. Scaling:

| Value | Unit per count |
|-------|----------------|
| `vin` | 0.05 V |
| `vout` | 0.1 V |
| `iin` | 0.005 A; 0.0025 A for generations below `0x24`; multiplied by 5 above `0x5F` |
| temperature | 0.1 °C, signed 12 bit in `extra`, present when status bit 5 is set |

The generation is the number in brackets at the end of a module's version text.
Until Pharos knows it, it does not show current and power for that module.
Pharos has so far only run with modules of generation `0x41`; the two other
current scales have not been tried on real modules. The power calculated for
generation `0x41` is plausible, but has not been compared with an independent
meter or the inverter. On a bench supply `vin` and `vout` agreed with a meter to
0.3 V. With nothing connected to its output the module still reported 0.055 A.

## 6. Search

During a search the coordinator sets the search bit in its beacons. A module
without network answers with a search request on the search network id.

While a search runs, a gateway also reserves **star blocks**: stretches of 52
slots between the data slots and the contention slots. Their number is part of
the identity of a network and is announced in the beacon word during a search
only. They belong to another way of running these modules ("star") that Pharos
does not speak. In the first slot of the star blocks a gateway sends one
unprotected frame to network id 1 and route `0, 1, 0, 1` from the short address
1; its body has the size of a beacon and is empty except for the text
`^00Dis_FF\rNS12345` at offset 4.

Pharos keeps the star blocks of a network free and repeats that frame, for one
reason only: gateways do so in every search, and it has not been tried on real
modules whether a module without network is found without them. Nothing in the
search of Pharos itself depends on either. A network with 0 star blocks gets
neither the blocks nor the frame.

The coordinator answers with a search grant that carries the identity of the
network and a short id; the module stores them and joins like any other module.
A module fresh from the factory was found on channel 22 after 11 seconds and, in a
second run on channel 15, after 75 seconds.

By default Pharos grants only modules that are listed in the inventory. The
option "everything in range" also admits others; they then appear as modules
without a label.

## 7. What the coordinator does (`air/coordinator.py`)

- sends three beacons per block and keeps them with the stick two blocks ahead;
- keeps a seat for every module attached directly to it and lists the seated
  modules in the beacon (`air/roster.py`). The rules are Pharos' own: a module
  is listed while it was heard within the last two minutes; after that its
  seat stays reserved for another 90 seconds, longer than a module needs to
  notice that it is no longer listed, and only then goes to someone else. With
  more than eight listed modules the beacons take turns. Tag places that are
  not needed carry the coordinator's own tag;
- answers join requests and, during a search, search requests;
- collects reports and drops repeats;
- switches the plant by setting or clearing the power bit of the beacon.

It never sends while another coordinator is heard in the same network. To
continue the network of a gateway it waits until that gateway has been silent
for two blocks and then carries on with the same clock (`takeover`).

Sending is off after every start of the stick firmware and needs an explicit
confirmation by the user.

## 8. Reading a gateway over its serial line (`src/pharos/wired`)

A plant that ran on a gateway keeps its identity in that gateway. Pharos can
read it over the gateway's RS485 line (38 400 baud) or through a network
adapter for that line.

```
7E 07  address(2) opcode(2) data check(2)  7E 08
```

Seven byte values that must not appear inside a message are written as `7E`
plus an index. The check is little-endian. A gateway answers with bit 15 set in
the address. Addresses start at `0x1201`.

Pharos sends only questions:

| Question | Answer |
|----------|--------|
| version | version text |
| serial | serial number of the gateway |
| configuration | 36 bytes: channel, network id, fanout, contention slots, threshold, key, floor |
| table, page n | 12 records of serial number and short id; bit 15 marks a module that is listed but has not joined |

Reading changes nothing on the gateway. One function of `wired/reader.py`
does: `set_passive`. A gateway reports a channel word (`0x0E` → `0x0F`); bit
15 of it means that the gateway only listens and sends no beacons. Writing the
word back with that bit set or cleared (`0x0C` → `0x0D`) stops the gateway's
network or starts it again. Pharos uses it, after a confirmation, to hand a
plant to the stick without unplugging the gateway.

A gateway with `G8.59` that was started again this way kept the timing of its
beacons but filled them with zeros (100 bytes, valid check sum), and no module
reported to it. Its configuration was unchanged. After it had been without power
for some seconds its beacons were complete again.

### Running a plant through the gateway (`wired/session.py`)

A gateway runs the radio network by itself. The host fetches what the gateway
collected and hands it commands:

| Exchange | Content |
|----------|---------|
| `0x148` → `0x149` | "give me collected entries": `remembered(2) next(2) count(1)`. The answer carries a header and the entries, each `kind(1) short id(2) address(2) sequence(1) size(1) data`. `next` releases everything before it; `count` 0 only asks which number comes next, and `next` is ignored then. |
| `0xB0F` → `0xB10` | a command for a module: `0(2) opcode(2) sequence(1) short id(2) data`; only while the gateway reports free buffers |
| `0xB00` → `0xB01` | one byte: 1 lets the modules produce, 0 switches them off; the answer repeats it |

The header of `0x149` is `version(1) left out(1) [count(1)] [free(1)]
[special(2)] [capacity(2)] [number high(1)] number low(1) position(2)`. A bit
in `left out` marks a field that is missing because it did not change; the
gateway does that once the host says it remembers the last answer. The upper
two bits of `version` extend `position` to the 16 minute cycle.

Entries of kind `0x31` are measurements in the single record form (15 bytes,
see `wire/measure.py`), kind `0x07` is the answer to a text command.

Measured on a gateway with 22 modules: an answer holds as many entries as were
asked for, up to the 64 tried, and takes about 11 ms plus 6 ms per entry at
38400 baud. The modules together produced about 11 entries a second. Pharos asks
for 16 at once. `capacity` was always 512, with entries waiting or without, so it
is presumably the size of the store and not its filling.

Pharos sends `0xB00` only when the user switches. A gateway that restarts may
no longer know that the plant is switched off, so an "off" is told again every
five minutes and at once after anything a restart can look like from the host:
a new connection, an unanswered request, a break in the numbering of the
entries. Pharos never sends "on" by itself. It knows of no way to ask a gateway
whether the modules are switched on, so until the user switches for the first
time it shows the state as unknown.

The entries are numbered with 16 bits. When the gateway answers with another
number than asked for, Pharos follows it. A gateway that is ahead by less than
half the number range has probably dropped entries that were not fetched in
time; otherwise it counts anew after a restart. The two cannot be told apart
for certain.

## 8a. Serial numbers and sticker codes (`plant/labels.py`)

A module is identified by its serial number, 16 hex digits; the first six are
the same for all modules of a plant. The sticker of a module shows a shorter
code: the serial number without those six digits, the first run of zeros after
the leading digit replaced by a dash, and a check letter at the end. The check
letter is a 4 bit CRC (x^4 + x + 1, start value 15, four zero bits first) over
the eight bytes of the serial number, written as one of `GHJKLMNPRSTVWXYZ`.
Pharos accepts either form when a module is entered.

## 9. The radio stick

The host talks to the stick over USB with a small protocol of its own,
described in [`firmware/pharos-radio/PROTOCOL.md`](../firmware/pharos-radio/PROTOCOL.md)
and implemented in `air/link.py`. The stick counts slots, reports every frame it
hears with slot and signal strength, and sends a frame exactly in the slot the
host names.
