"""The device connection on Linux: the Rust build's own XPC unit tests, TLS-PSK
against OpenSSL (both suites), and a stand-in for the device's RemotePairing
service: pair-verify with the saved record, createListener, the TLS-PSK
tunnel, CDTunnel, and the first packet of our TCP stack through it (a SYN to
the RSD port). A host the device does not know is NotPaired.

    python3 -I tests/test_device.py"""

import base64
import json
import os
import socket
import ssl
import struct
import subprocess
import sys
import threading
import time
import unittest
import uuid

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import helpers  # noqa: E402,F401  (a scratch BARISTORE_HOME)
import mock_pairing_device  # noqa: E402
from baristore import crypto  # noqa: E402
from baristore.device import rppairing, session, tls_psk, xpc  # noqa: E402
from baristore.pairing import identity, tlv8  # noqa: E402


class Xpc(unittest.TestCase):
    """The Rust build's src/device/xpc.rs tests."""

    def test_roundtrip(self):
        v = {"MessageType": "Handshake", "n": 7, "u": uuid.UUID(bytes=bytes([1]) * 16), "ok": True,
             "list": [xpc.I64(-3), b"\x01\x02\x03"], "empty": {}}
        self.assertEqual(xpc.decode_payload(xpc.encode_payload(v)), v)

    def test_file_transfer_is_encoded_as_idevice_does(self):
        out = xpc.encode_payload(xpc.FileTransfer(2, 0x1234))[8:]
        self.assertEqual(out[:4], struct.pack("<I", 0x1A000))
        self.assertEqual(out[4:12], struct.pack("<Q", 2))
        self.assertEqual(out[12:], xpc.encode_payload({"s": 0x1234})[8:])

    def test_ints(self):
        self.assertEqual(xpc.encode_payload(3)[8:12], struct.pack("<I", 0x4000))
        self.assertEqual(xpc.encode_payload(-1)[8:12], struct.pack("<I", 0x3000))
        self.assertEqual(xpc.encode_payload(True)[8:12], struct.pack("<I", 0x2000))


def psk_server_context():
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.maximum_version = ssl.TLSVersion.TLSv1_2
    ctx.set_ciphers("PSK-AES256-CBC-SHA384:PSK-AES128-CBC-SHA")
    return ctx


class TlsPsk(unittest.TestCase):
    @unittest.skipUnless(subprocess.run(["which", "openssl"], capture_output=True).returncode == 0, "no openssl")
    def test_against_openssl_both_suites(self):
        psk = os.urandom(32)
        for cipher in ("PSK-AES256-CBC-SHA384", "PSK-AES128-CBC-SHA"):
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
            with subprocess.Popen(["openssl", "s_server", "-accept", "127.0.0.1:%d" % port, "-nocert",
                                   "-psk", psk.hex(), "-cipher", cipher, "-tls1_2", "-quiet", "-naccept", "1"],
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as server:
                try:
                    for _ in range(50):
                        try:
                            sock = socket.create_connection(("127.0.0.1", port), timeout=5)
                            break
                        except OSError:
                            time.sleep(0.1)
                    with sock:
                        reader, writer = tls_psk.connect(sock, psk)
                        writer.write(b"x" * 40000 + b"\n")
                        got = b""
                        while len(got) < 40001:
                            got += server.stdout.read1(65536)
                        self.assertEqual(got, b"x" * 40000 + b"\n")
                        server.stdin.write(b"hello back\n")
                        server.stdin.flush()
                        self.assertEqual(reader.read(), b"hello back\n")
                finally:
                    server.kill()

    def test_wrong_key_fails(self):
        a, b = socket.socketpair()
        ctx = psk_server_context()
        ctx.set_psk_server_callback(lambda identity: bytes(32))

        def serve():
            try:
                ctx.wrap_socket(b, server_side=True).recv(10)
            except (ssl.SSLError, OSError):
                pass

        threading.Thread(target=serve, daemon=True).start()
        with self.assertRaises(tls_psk.TlsError):
            tls_psk.connect(a, os.urandom(32))
        a.close()
        b.close()


RSD_PORT = 58783


class MockDevice(threading.Thread):
    """The device's RemotePairing service, as far as the tunnel's first packet."""

    def __init__(self, known_host_public):
        super().__init__(daemon=True)
        self.known = known_host_public
        self.listener = socket.create_server(("127.0.0.1", 0))
        self.port = self.listener.getsockname()[1]
        self.first_packet = None
        self.verified = False
        self.error = None

    def send(self, sock, message, seq):
        body = json.dumps({"message": message, "originatedBy": "device", "sequenceNumber": seq}).encode()
        sock.sendall(b"RPPairing" + len(body).to_bytes(2, "big") + body)

    def recv(self, sock):
        head = rppairing.read_exact(sock, 11)
        assert head[:9] == b"RPPairing"
        return json.loads(rppairing.read_exact(sock, int.from_bytes(head[9:], "big")))["message"]

    def pairing_data(self, sock, entries, seq):
        self.send(sock, {"plain": {"_0": {"event": {"_0": {"pairingData": {"_0": {
            "data": base64.b64encode(tlv8.encode(entries)).decode(), "kind": "verifyManualPairing"}}}}}}}, seq)

    def run(self):
        try:
            self.serve()
        except Exception as e:      # the test reports it
            self.error = e

    def serve(self):
        conn, _ = self.listener.accept()
        self.listener.close()
        hello = self.recv(conn)["plain"]["_0"]["request"]["_0"]["handshake"]["_0"]
        assert hello["wireProtocolVersion"] == rppairing.WIRE_VERSION and hello["hostOptions"]["attemptPairVerify"]
        self.send(conn, {"plain": {"_0": {"response": {"_1": {"handshake": {"_0": {
            "peerDeviceInfo": {"name": "Mock device"}}}}}}}}, 0)
        m1 = tlv8.decode(base64.b64decode(self.recv(conn)["plain"]["_0"]["event"]["_0"]["pairingData"]["_0"]["data"]))
        private, public = crypto.x25519_pair()
        shared = crypto.x25519_shared(private, m1[tlv8.PUBLIC_KEY])
        self.pairing_data(conn, [(tlv8.STATE, b"\x02"), (tlv8.PUBLIC_KEY, public)], 1)
        m3 = tlv8.decode(base64.b64decode(self.recv(conn)["plain"]["_0"]["event"]["_0"]["pairingData"]["_0"]["data"]))
        key = crypto.hkdf_sha512(shared, b"Pair-Verify-Encrypt-Salt", b"Pair-Verify-Encrypt-Info")
        inner = tlv8.decode(crypto.chacha_open(key, b"\0\0\0\0PV-Msg03", m3[tlv8.ENCRYPTED_DATA]))
        if not mock_pairing_device.ed25519_verify(self.known, inner[tlv8.SIGNATURE],
                                     m1[tlv8.PUBLIC_KEY] + inner[tlv8.IDENTIFIER] + public):
            self.pairing_data(conn, [(tlv8.STATE, b"\x04"), (tlv8.ERROR, b"\x02")], 2)
            self.recv(conn)         # pairVerifyFailed
            conn.close()
            return
        self.verified = True
        self.pairing_data(conn, [(tlv8.STATE, b"\x04")], 2)
        client = crypto.hkdf_sha512(shared, b"\0" * 64, b"ClientEncrypt-main")
        server = crypto.hkdf_sha512(shared, b"\0" * 64, b"ServerEncrypt-main")
        sealed = base64.b64decode(self.recv(conn)["streamEncrypted"]["_0"])
        nonce = bytes(12)
        request = json.loads(crypto.chacha_open(client, nonce, sealed))["request"]["_0"]["createListener"]
        assert base64.b64decode(request["key"]) == shared and request["transportProtocolType"] == "tcp"
        tunnel = socket.create_server(("127.0.0.1", 0))
        answer = {"response": {"_1": {"createListener": {"port": tunnel.getsockname()[1]}}}}
        self.send(conn, {"streamEncrypted": {"_0": base64.b64encode(
            crypto.chacha_seal(server, nonce, json.dumps(answer).encode())).decode()}}, 3)
        raw, _ = tunnel.accept()
        tunnel.close()
        ctx = psk_server_context()
        ctx.set_psk_server_callback(lambda identity: shared)
        tls = ctx.wrap_socket(raw, server_side=True)
        got = b""
        while len(got) < 10 or len(got) < 10 + int.from_bytes(got[8:10], "big"):
            got += tls.recv(4096)
        assert got[:8] == b"CDTunnel"
        asked = json.loads(got[10:10 + int.from_bytes(got[8:10], "big")])
        assert asked["type"] == "clientHandshakeRequest"
        reply = json.dumps({"clientParameters": {"address": "fd00::2", "mtu": 1280}, "serverAddress": "fd00::1",
                            "serverRSDPort": RSD_PORT, "type": "serverHandshakeResponse"}).encode()
        tls.sendall(b"CDTunnel" + len(reply).to_bytes(2, "big") + reply)
        packet = b""
        while len(packet) < 40 or len(packet) < 40 + int.from_bytes(packet[4:6], "big"):
            packet += tls.recv(4096)
        self.first_packet = packet
        time.sleep(0.5)
        tls.close()
        conn.close()


class Tunnel(unittest.TestCase):
    def setUp(self):
        self.record = identity.PairingRecord(identity.HostIdentity.generate(), identity.Peer(
            "00008140-MOCK", "11111111-2222-3333-4444-555555555555", "Mock device", "iPhone17,1", bytes(16),
            crypto.ed25519_public(os.urandom(32))))

    def device(self, known):
        d = MockDevice(known)
        d.start()
        os.environ["BARISTORE_DEVICE"] = "127.0.0.1:%d" % d.port
        return d

    def tearDown(self):
        os.environ.pop("BARISTORE_DEVICE", None)

    def test_pair_verify_tunnel_and_the_first_packet(self):
        d = self.device(self.record.host.public_key())
        t = session.Tunnel(self.record)
        try:
            self.assertEqual(t.rsd_port, RSD_PORT)
            threading.Thread(target=lambda: self.try_connect(t), daemon=True).start()
            for _ in range(100):
                if d.first_packet or d.error:
                    break
                time.sleep(0.05)
            self.assertIsNone(d.error)
            p = d.first_packet
            self.assertEqual(p[0] >> 4, 6)                                       # IPv6
            self.assertEqual(p[6], 6)                                            # TCP
            self.assertEqual(socket.inet_ntop(socket.AF_INET6, p[8:24]), "fd00::2")
            self.assertEqual(socket.inet_ntop(socket.AF_INET6, p[24:40]), "fd00::1")
            self.assertEqual(int.from_bytes(p[42:44], "big"), RSD_PORT)
            self.assertEqual(p[53] & 0x12, 0x02)                                # SYN, no ACK
        finally:
            t.close()

    @staticmethod
    def try_connect(t):
        try:
            t.stack.connect(RSD_PORT)
        except Exception:
            pass

    def test_a_host_the_device_does_not_know(self):
        d = self.device(crypto.ed25519_public(os.urandom(32)))
        with self.assertRaises(session.NotPaired):
            session.Tunnel(self.record)
        d.join(5)
        self.assertFalse(d.verified)
        self.assertIsNone(d.error)


if __name__ == "__main__":
    unittest.main()
