"""Wire formats: checks, encryption, frames, packets, tree addresses, measurements."""
import pytest

from pharos.wire import ccm, crc, mac, measure, packets, tree

KEY = bytes(range(16))
FANOUT = (12, 2, 2, 1, 0, 0, 0, 0)


def test_checks():
    assert crc.frame_check(b"123456789") == 0x2189           # CRC-16/KERMIT
    assert crc.packet_check(b"123456789") == 0x837F
    assert crc.packet_check(b"") == 0x8408


def test_aes_and_ccm_published_vectors():
    block = ccm.Aes128(KEY).encrypt(bytes.fromhex("00112233445566778899aabbccddeeff"))
    assert block.hex() == "69c4e0d86a7b0430d8cdb78070b4c55a"                               # FIPS 197 C.1
    key = bytes.fromhex("C0C1C2C3C4C5C6C7C8C9CACBCCCDCECF")
    nonce = bytes.fromhex("00000003020100A0A1A2A3A4A5")
    sealed = ccm.seal(key, nonce, bytes(range(8)), bytes(range(8, 31)), 8)
    assert sealed.hex().upper() == "588C979A61C663D2F066D0C2C0F989806D5F6B61DAC38417E8D12CFDF926E0"   # RFC 3610 #1
    assert ccm.unseal(key, nonce, bytes(range(8)), sealed, 8) == bytes(range(8, 31))
    assert ccm.unseal(key, nonce, bytes(range(8)), sealed[:-1] + bytes([sealed[-1] ^ 1]), 8) is None


def test_frame_round_trip_protected_and_open():
    route = mac.Route(0xFFF1, 1, 0, 1)
    for key in (KEY, None):
        raw = mac.build(b"payload", seq=7, dst_pan=0x5A5A, dst=route, key=key, counter=42)
        frame = mac.parse(mac.with_check(raw), key)
        assert frame.check_ok and frame.is_data and frame.body == b"payload" and frame.route == route
        assert (frame.seq, frame.dst_pan, frame.src_pan, frame.protected) == (7, 0x5A5A, 0x5A5A, key is not None)
    sealed = mac.with_check(mac.build(b"payload", seq=7, dst_pan=0x5A5A, dst=route, key=KEY, counter=42))
    assert mac.parse(sealed, bytes(16)).authentic is False
    assert mac.parse(sealed, None).body is None and mac.parse(sealed, None).counter == 42
    assert not mac.parse(sealed[:-1] + b"\x00", KEY).check_ok
    with pytest.raises(mac.Malformed):
        mac.parse(b"\x01\x02")


def test_frame_layout_is_fixed():
    raw = mac.build(b"\x00\x07", seq=1, dst_pan=4, src_pan=0x5A5A, dst=mac.Route(13, 1, 13, 1), key=KEY, counter=5)
    assert raw.hex() == "09cc01040001000d0001000d005a5a000000000000000005000000006bcc5cd44735"
    assert mac.build(b"", seq=0, dst_pan=1, dst=mac.Route(0, 1, 0, 1), src=1, src_size=2)[:2] == b"\x41\x8c"


def test_tree_addresses():
    assert [tree.span(FANOUT, d) for d in (1, 2, 3, 4)] == [11, 5, 2, 1]
    assert [tree.child_address(FANOUT, 1, 0, i) for i in (0, 1, 2)] == [2, 13, 24]
    assert tree.child_address(FANOUT, 13, 1, 0) == 14 and tree.child_index(FANOUT, 1, 0, 24) == 2
    assert tree.child_index(FANOUT, 1, 0, 14) is None
    assert tree.first_hop(FANOUT, 14) == 13 and tree.first_hop(FANOUT, 2) == 2 and tree.first_hop(FANOUT, 500) is None
    assert tree.depth_count(FANOUT) == 5 and tree.first_data_slot(FANOUT) == 93


def test_beacon_fields_and_bytes():
    beacon = packets.Beacon(pan=0x5A5A, epoch=6, children=2, child_tags=(3, 4, 0, 0, 0, 0, 0, 0), threshold=20,
                            floor=20).at(13 * 12000 + 801)
    body = beacon.pack()
    assert len(body) == 68 and packets.Beacon.check_ok(body)
    assert body.hex() == ("00035d0700ff000200010321080085005a5a0614980000000030" + "00" * 10 + "00030004" +
                          "00" * 12 + "0c020201000000000000001cc6b50000")
    back = packets.Beacon.unpack(body)
    assert back == beacon and back.minute == 13 and back.slot == 801 and back.power_on and not back.searching
    assert packets.Beacon.unpack(bytes(body[:4]) + b"\x77" + body[5:]).pack()[4] == 0x77     # unknown bytes survive
    off = packets.Beacon(pan=1, mode=packets.MODE_MARK | packets.MODE_LISTED)
    assert not off.power_on and packets.Beacon.unpack(off.pack()).mode == 0x88


def test_join_packets():
    request = packets.JoinRequest("AABBCC4000A10003", 1, 3)
    assert packets.JoinRequest.unpack(request.pack()) == request and len(request.pack()) == 16
    reply = packets.JoinReply("AABBCC4000A10003", 1, 0, 0x5A5A, packets.key_check(KEY))
    assert reply.pack().hex() == "00020000aabbcc4000a1000300010000000000005a5a" + "%04x" % packets.key_check(KEY)
    assert packets.JoinReply.unpack(reply.pack()) == reply
    with pytest.raises(ValueError):
        packets.JoinReply("AABBCC4000A10003", 1, 0, 0x5A5A, 0, status=0x0D).pack()


def test_data_and_search_packets():
    data = packets.Data(packets.OP_TEXT, packets.text_command("Version"), seq=9)
    assert data.pack().hex() == "000700000001000614090000" + b"^00Version\r\x00".hex()
    assert packets.Data.unpack(data.pack()) == data
    grant = packets.SearchGrant("AABBCC4000A10003", 2, 0x6B6B, 22, KEY)
    assert len(grant.pack()) == 32 and packets.SearchGrant.unpack(grant.pack()) == grant
    for bad in (dict(short_id=1), dict(channel=27), dict(pan=0x4321), dict(key=b"short")):
        with pytest.raises(ValueError):
            packets.SearchGrant(**dict(dict(serial="AABBCC4000A10003", short_id=2, pan=0x6B6B, channel=22, key=KEY),
                                       **bad)).pack()
    request = packets.SearchRequest("AABBCC4000A10003", 14, 13, 0, 0x4D4D, 77)
    assert packets.SearchRequest.unpack(request.pack()) == request


def _series(entries, flags=0x09, extra=0x0123, link=0x50, powerline=None):
    body = bytes([measure.FORM_SERIES, flags]) + extra.to_bytes(2, "big") + bytes([link])
    for second, status, vin, minute, vout, iin in entries:
        body += bytes([second]) + status.to_bytes(2, "big") + bytes([200, 1]) + \
            (vin << 28 | minute << 24 | vout << 12 | iin).to_bytes(5, "big")
    body += bytes([0xFF] + [0] * 9) * (6 - len(entries))
    return body + (bytes([powerline]) if powerline is not None else b"")


def test_measurements():
    samples = measure.decode(_series([(10, 0x0020, 0x2D0, 5, 0x190, 0x321), (12, 0x0000, 0x2D1, 5, 0x191, 0x322)],
                                     powerline=7), now_slot=5 * 12000)
    assert [s.when for s in samples] == [5 * 12000 + 2000, 5 * 12000 + 2400]
    first = samples[0].reading(0x41)
    assert first["vin"] == pytest.approx(36.0) and first["vout"] == pytest.approx(40.0)
    assert first["iin"] == pytest.approx(4.005) and first["pin"] == pytest.approx(36.0 * 4.005)
    assert first["temperature"] == pytest.approx(29.1) and first["link"] == 0x50 and first["powerline"] == 7
    assert samples[1].reading(0x41)["temperature"] is None
    assert samples[0].reading(0x20)["iin"] == pytest.approx(0x321 * 0.0025)
    assert samples[0].reading(0x60)["iin"] == pytest.approx(0x321 * 5 * 0.005)


def test_minute_is_completed_from_the_receivers_clock():
    partial = _series([(10, 0, 1, 2, 1, 1)], flags=0x01)
    assert measure.decode(partial, now_slot=7 * 12000)[0].when == 6 * 12000 + 2000
    assert measure.decode(partial, now_slot=1 * 12000)[0].when == 14 * 12000 + 2000      # wraps around the cycle
    assert [measure.complete_minute(low, 9) for low in range(4)] == [8, 9, 6, 7]
    assert measure.decode(_series([(60, 0, 1, 2, 1, 1)]), 0) == []                         # second out of range
    assert measure.generation_of("Module 1.0 (41)\r") == 0x41 and measure.generation_of("x") is None
