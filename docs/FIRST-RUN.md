# First run

After installation open `http://<address>:8788` (on the Raspberry Pi image:
`http://pharos.local:8788`). Without a stored plant Pharos opens the setup
assistant. `python3 -m pharos serve --demo` shows the interface with made-up
values and without a stick.

## New plant

1. **Radio stick** – plug the stick in. If it does not run the Pharos firmware
   yet, the assistant writes it.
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

If the old gateway cannot be read any more, set the plant up as a new one. The
modules then get a new identity through the module search.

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
