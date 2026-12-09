import ipaddress
import socket
from unittest import mock

from django.test import SimpleTestCase

from previews.errors import BlockedURL, TargetUnavailable, UnknownHost
from previews.ssrf import is_public_address, resolve_target


def fake_dns(table):
    """Replace getaddrinfo with a fixed name -> addresses table (no network)."""

    def getaddrinfo(host, port, *args, **kwargs):
        try:  # an IP literal "resolves" to itself, like the real resolver
            return [
                (socket.AF_INET, socket.SOCK_STREAM, 6, "", (str(ipaddress.ip_address(host)), port))
            ]
        except ValueError:
            pass
        if host not in table:
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in table[host]]

    return mock.patch("previews.ssrf.socket.getaddrinfo", getaddrinfo)


class PublicAddressTests(SimpleTestCase):
    def test_internal_and_special_addresses_are_refused(self):
        for address in [
            "127.0.0.1",  # loopback
            "10.0.0.5",  # private
            "172.18.0.3",  # private: Docker's default networks
            "192.168.1.1",  # private: home routers
            "169.254.169.254",  # link-local: cloud metadata service
            "100.64.0.1",  # carrier-grade NAT
            "0.0.0.0",  # "this host"
            "224.0.0.1",  # multicast
            "::1",  # IPv6 loopback
            "fc00::1",  # IPv6 private
            "fe80::1",  # IPv6 link-local
            "::ffff:127.0.0.1",  # IPv4 loopback hidden in IPv6
        ]:
            with self.subTest(address=address):
                self.assertFalse(is_public_address(ipaddress.ip_address(address)))

    def test_public_addresses_are_allowed(self):
        for address in ["93.184.215.14", "2606:4700:4700::1111"]:
            with self.subTest(address=address):
                self.assertTrue(is_public_address(ipaddress.ip_address(address)))


class ResolveTargetTests(SimpleTestCase):
    def test_public_name_resolves_to_its_address(self):
        with fake_dns({"example.com": ["93.184.215.14"]}):
            target = resolve_target("https://example.com/page")

        self.assertEqual(str(target.ip), "93.184.215.14")
        self.assertEqual((target.hostname, target.port), ("example.com", 443))

    def test_name_pointing_inside_is_blocked(self):
        with fake_dns({"redis": ["172.18.0.3"]}), self.assertRaises(BlockedURL):
            resolve_target("http://redis/")

    def test_one_private_address_among_public_ones_is_blocked(self):
        with (
            fake_dns({"tricky.example": ["93.184.215.14", "127.0.0.1"]}),
            self.assertRaises(BlockedURL),
        ):
            resolve_target("http://tricky.example/")

    def test_ip_written_as_a_number_is_still_checked(self):
        # 2130706433 is 127.0.0.1 written as one decimal number; the real
        # resolver understands it, so the check must happen after resolving.
        with fake_dns({"2130706433": ["127.0.0.1"]}), self.assertRaises(BlockedURL):
            resolve_target("http://2130706433/")

    def test_non_web_ports_are_blocked(self):
        for url in ["http://example.com:6379/", "http://example.com:5432/"]:
            with self.subTest(url=url), self.assertRaises(BlockedURL):
                resolve_target(url)

    def test_invalid_port_is_blocked(self):
        with self.assertRaises(BlockedURL):
            resolve_target("http://example.com:99999/")

    def test_other_schemes_credentials_and_missing_host_are_blocked(self):
        for url in ["ftp://example.com/", "http://user:pass@example.com/", "http:///path"]:
            with self.subTest(url=url), self.assertRaises(BlockedURL):
                resolve_target(url)

    def test_name_that_does_not_exist_is_final(self):
        # NXDOMAIN: retrying won't make it exist (422, the caller marks it failed).
        with fake_dns({}), self.assertRaises(UnknownHost) as raised:
            resolve_target("https://bugingo-innocent.mee/")

        self.assertEqual(
            (raised.exception.status_code, raised.exception.reason), (422, "unknown_host")
        )

    def test_invalid_host_name_is_final(self):
        with self.assertRaises(UnknownHost):
            resolve_target(f"https://{'a' * 64}.example/")

    def test_temporary_dns_failure_may_be_retried(self):
        def dns_server_unreachable(*args, **kwargs):
            raise socket.gaierror(socket.EAI_AGAIN, "Temporary failure in name resolution")

        with (
            mock.patch("previews.ssrf.socket.getaddrinfo", dns_server_unreachable),
            self.assertRaises(TargetUnavailable),
        ):
            resolve_target("https://example.com/")
