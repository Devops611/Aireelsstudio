import os
import unittest
from email.message import Message
from unittest.mock import patch

import proxy_context


class ProxyContextTests(unittest.TestCase):
    def test_direct_connection_never_trusts_headers(self):
        with patch.dict(os.environ, {'TRUSTED_PROXY_CIDRS': ''}):
            self.assertEqual(proxy_context.client_ip('203.0.113.9', {'X-Real-IP':'198.51.100.1'}), '203.0.113.9')
        with patch.dict(os.environ, {'TRUSTED_PROXY_CIDRS':'172.30.71.2/32'}):
            self.assertEqual(proxy_context.client_ip('203.0.113.9', {'X-Real-IP':'198.51.100.1'}), '203.0.113.9')

    def test_exact_proxy_and_ipv6_network(self):
        with patch.dict(os.environ, {'TRUSTED_PROXY_CIDRS':'172.30.71.2/32,2001:db8:1::/64'}):
            self.assertEqual(proxy_context.client_ip('172.30.71.2', {'X-Real-IP':'198.51.100.7'}), '198.51.100.7')
            self.assertEqual(proxy_context.client_ip('2001:db8:1::a', {'X-Real-IP':'2001:db8:2:0:0:0:0:7'}), '2001:db8:2::7')
            self.assertEqual(proxy_context.client_ip('::ffff:172.30.71.2', {'X-Real-IP':'::ffff:198.51.100.7'}), '198.51.100.7')
            self.assertEqual(proxy_context.valid_config(), [])

    def test_malformed_chains_and_duplicates_fall_back(self):
        with patch.dict(os.environ, {'TRUSTED_PROXY_CIDRS':'172.30.71.2'}):
            for bad in ('198.51.100.1, 198.51.100.2','198.51.100.1:443','client.example','[::1]','fe80::1%eth0','0.0.0.0','224.0.0.1','x'*100,''):
                with self.subTest(value=bad):
                    self.assertEqual(proxy_context.client_ip('172.30.71.2', {'X-Real-IP':bad}), '172.30.71.2')
            headers=Message();headers['X-Real-IP']='198.51.100.1';headers['X-Real-IP']='198.51.100.2'
            self.assertEqual(proxy_context.client_ip('172.30.71.2', headers), '172.30.71.2')
            self.assertEqual(proxy_context.client_ip('172.30.71.2', {'X-Forwarded-For':'198.51.100.3'}), '172.30.71.2')

    def test_invalid_configuration_disables_all_trust(self):
        for value in ('0.0.0.0/0','::/0','172.30.71.2/32,garbage','172.30.71.2/24','172.30.71.2,,127.0.0.1',','.join(['127.0.0.1']*33)):
            with self.subTest(value=value), patch.dict(os.environ, {'TRUSTED_PROXY_CIDRS':value}):
                self.assertTrue(proxy_context.valid_config())
                self.assertEqual(proxy_context.client_ip('172.30.71.2', {'X-Real-IP':'198.51.100.1'}),'172.30.71.2')
        self.assertEqual(proxy_context.client_ip('not-an-ip',{}),'unknown-peer')

if __name__=='__main__': unittest.main()
