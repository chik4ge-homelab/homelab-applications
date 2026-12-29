#!/usr/bin/env python3
"""Probe the private Minecraft Gateway through a local kubectl port-forward."""
import argparse
import ipaddress
import json
import socket
import struct
import uuid

HOSTS = {
    "mc.chik4ge.me": 763,
    "vanilla.cube-region.org": 769,
    "miniaturia.cube-region.org": 340,
    "cocricot.cube-region.org": 340,
}
SIGNATURE = b"\r\n\r\n\x00\r\nQUIT\n"
MAX_PACKET = 1024 * 1024


def varint(value):
    result = bytearray()
    while value > 127:
        result.append((value & 127) | 128)
        value >>= 7
    result.append(value)
    return bytes(result)


def read_varint(stream):
    value = 0
    for shift in range(0, 35, 7):
        byte = stream.read(1)
        if not byte:
            raise EOFError("connection closed")
        value |= (byte[0] & 127) << shift
        if byte[0] < 128:
            return value
    raise ValueError("invalid VarInt")


def packet(body):
    return varint(len(body)) + body


def probe(port, host, protocol, source, login):
    hostname = host.encode()
    handshake = (b"\x00" + varint(protocol) + varint(len(hostname)) + hostname
                 + struct.pack("!H", 25565) + (b"\x02" if login else b"\x01"))
    address = socket.inet_aton(source) + socket.inet_aton("192.0.2.1")
    proxy = SIGNATURE + b"\x21\x11\x00\x0c" + address + struct.pack("!HH", 12345, 25565)
    if login:
        name = b"phase0_probe"
        request = b"\x00" + varint(len(name)) + name
        if protocol == 763:
            request += b"\x00"
        elif protocol == 769:
            request += uuid.uuid4().bytes
    else:
        request = b"\x00"
    with socket.create_connection(("127.0.0.1", port), timeout=8) as connection:
        connection.settimeout(8)
        connection.sendall(proxy + packet(handshake) + packet(request))
        with connection.makefile("rb") as stream:
            length = read_varint(stream)
            if not 0 < length <= MAX_PACKET:
                raise ValueError("invalid packet length")
            body = stream.read(length)
            if len(body) != length:
                raise EOFError("incomplete packet")
    from io import BytesIO
    payload = BytesIO(body)
    kind = read_varint(payload)
    if login:
        return {"packet": kind, "encryption_challenge": kind == 1}
    if kind != 0:
        raise ValueError("unexpected status packet")
    size = read_varint(payload)
    data = json.loads(payload.read(size))
    return {"version": data.get("version", {}).get("name")}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=32565)
    parser.add_argument("--source-ip", default="203.0.113.4")
    parser.add_argument("--host", choices=list(HOSTS), action="append")
    parser.add_argument("--trailing-dot", action="store_true",
                        help="send a fully qualified hostname with a trailing dot")
    parser.add_argument("--login-challenge", action="store_true",
                        help="send an unauthenticated login start; may trigger rate limits")
    args = parser.parse_args()
    source = str(ipaddress.IPv4Address(args.source_ip))
    failed = False
    for host in args.host or HOSTS:
        try:
            address = host + "." if args.trailing_dot else host
            result = probe(args.port, address, HOSTS[host], source, args.login_challenge)
            if args.login_challenge and not result["encryption_challenge"]:
                failed = True
            print(json.dumps({"host": host, **result}))
        except (OSError, EOFError, ValueError) as error:
            failed = True
            print(json.dumps({"host": host, "error": str(error)}))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
