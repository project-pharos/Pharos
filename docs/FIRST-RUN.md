# First run

After installation open `http://<address>:8788` (on the Raspberry Pi image:
`http://pharos.local:8788`). Without a stored plant Pharos opens the setup
assistant. `python3 -m pharos serve --demo` shows the interface with made-up
values and without a stick.

## New plant

1. **Radio stick** – plug the stick in. If it does not run the Pharos firmware
   yet, the assistant writes it. The Sonoff sticks need no button for that; for
   the Makerdiary stick the assistant says when to hold it. The Sonoff Dongle Max
   with CC2674P10 (Dongle-MP10) first needs the link firmware named below, also for USB.
   The Dongle-M has
   to be set to USB with 115200 baud in its own web interface. The network mode of
   its maker is not supported; to use it over Ethernet or Wi-Fi it needs the
   [Pharos link firmware](../firmware/pharos-link-esp32/README.md).
2. **Network identity** – Pharos creates network id and key; you choose the
   channel.
3. **Add modules** – enter each module by serial number or by the code on its
   sticker and put it into its string.
4. **Sending** – switch sending on. From now on the stick runs the network.
5. **Module search** – modules without a network look for one every few
   minutes and only in daylight. Allow at least 30 minutes. A stick sends with
   less power than a gateway, and a module only accepts a network it hears well
   enough: put the stick as close to the modules as you can (a USB extension
   helps). Modules that are too far away may not be found.
6. **Assignment** – modules that joined without a label get one here.

## Plant that ran on a gateway

The network key is stored in the gateway and cannot be picked up over the air.

1. **Radio stick** – as above.
2. **Old gateway** – connect the RS485 line of the gateway to the computer
   (USB adapter, a built-in RS485 port whose direction the system switches, or
   a network adapter for that line). Disconnect the previous controller from
   the line first. Pharos reads channel, network id, key and
   module list and changes nothing on the gateway.
3. **Assignment** and **Add modules** – give every module its label and string.
4. **Sending** – choose *Prepare takeover* while the old gateway is still
   running. Then power the gateway off, or use *Silence the old gateway*:
   Pharos tells it over the RS485 line to stop sending (this can be undone in
   the same place). The stick continues the same network as soon as the
   gateway is silent; the modules do not have to search.

The gateway keeps the network and its module list, so it can take over again
later.

## Plant that ran on a gateway, without reading it (experimental)

No RS485 adapter and no key are needed: the modules get a new network over the
air. **There is no easy way back.** The modules forget the old network; for the old
gateway to take over again, the plant has to be set up anew with the app of its
maker. If you may want to go back, read the gateway as described above.

1. **Radio stick** – as above.
2. **Network identity** – leave the old gateway on and choose *Look for the old
   network*. Pharos proposes its channel for the new network, because modules
   look there first.
3. **Sending** – disconnect the old gateway from power, then switch sending on.
   From now on the plant produces nothing until the modules have moved. Pharos
   warns while it still hears another gateway on the channel.
4. **Module search** – modules that look for a network show up in a list. Compare
   them with the stickers, select your own and choose *Admit selected*. Modules of
   a neighbour whose own network is down can show up too.
5. **Assignment** – every module gets its label and string.

This has been tried with one module only: on a bench supply it moved from one
Pharos network to another and sent values ten seconds after it was admitted. It
asked for a network after 28 seconds, in another try after three minutes. Not tried: modules that come from a
gateway, several modules at once, and modules the stick reaches only by way of
another module. Until then it suits plants whose modules the stick hears itself.

## Plant that stays on its gateway

1. **Gateway** – connect the RS485 line of the gateway to the computer for good
   and disconnect the previous controller. Pharos reads the gateway and, after
   *Keep using*, fetches the measurements from it continuously.
2. **Assignment** and **Add modules** – give every module its label and string.

The gateway keeps running the radio network; Pharos never changes its settings
or its module list. Searching for new modules and a new network identity need
the stick. To move to the stick later, choose *Move to the radio stick* in the
assistant.

After a gateway was without power or silent, the modules form the network anew.
A module that finds no free place in it delivers no data; on the plant tried, that
lasted longer than 20 minutes for some modules. If that keeps happening, the stick
as coordinator may do better where it hears more modules directly.

## Moving from the previous controller over a network adapter

For a plant whose controller asks the gateway over RS485, with an RS485-to-Ethernet
adapter on that line. The controller is replaced; the gateway and the modules stay.

1. **Adapter** – it has to pass the bytes on unchanged ("transparent" or "TCP
   server"), 38400 baud, 8 data bits, no parity, 1 stop bit. A Modbus mode does not
   work, even if the port is called 502.
2. **Emergency shutdown** – if a shutdown switch is wired to the controller, stop
   here: it would lose its function.
3. **Disconnect A and B at the controller** and keep A and B between
   gateway and adapter connected. Take a photo of the terminals first.
4. **Power for the gateway** – it often gets its power from the controller, and a
   controller may switch that off again and again once the gateway no longer answers
   it: on one plant every 65 seconds, and no values arrived. Give the gateway a power
   supply of its own that fits its label. Disconnect plus and minus from the
   controller first; never connect both supplies.
5. **Setup assistant** – choose the plant that stays on its gateway, connection
   *Network (TCP)*, address and port of the adapter, then *Read gateway*. Compare
   the number of modules with your plant.
6. ***Keep using*** – Pharos now asks the gateway in place of the controller. The
   values appear within a minute in daylight.
7. **Assignment** – the gateway knows serial numbers only. Take label and position
   of each module from the documents or the app of the previous controller.

Way back: stop Pharos, remove the separate power supply, then connect plus, minus, A
and B to the controller again. Never let both
ask at the same time. While the controller is disconnected, its maker's app gets no
new values. The stick can take over later, see above.

## Coming from Pharos 1.x

The package carries plant, network identity, short ids and history over on
installation. By hand:

```bash
sudo python3 -m pharos import-v1 /var/lib/pharos/ffs
```

The old files are only read.

## Where things are

| | |
|-|-|
| Settings | `/etc/pharos/pharos.toml` |
| Data | `/var/lib/pharos` |
| Service | `systemctl status pharos`, `journalctl -u pharos` |
