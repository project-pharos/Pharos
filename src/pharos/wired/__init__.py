"""Reading an existing gateway over its serial line (RS485 adapter or a TCP bridge).

Pharos only reads here: the network identity (channel, network id, key) and the list of modules, so
that the radio stick can continue the network.  Nothing on the gateway is changed.
"""
