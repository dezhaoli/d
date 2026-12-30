#!/usr/bin/env python3
import binascii
import hashlib
import os
import sqlite3
import subprocess
import sys
from urllib.parse import urlparse


def parse_domain(hostname):
    parsed_url = urlparse(hostname)
    if parsed_url.scheme:
        domain = parsed_url.netloc
    else:
        raise ValueError('You must include a scheme with your hostname')
    labels = domain.split('.')
    for i in range(2, len(labels) + 1):
        domain = '.'.join(labels[-i:])
        yield domain
        yield '.' + domain


def get_safe_storage_password(browser):
    proc = subprocess.run(
        ['security', 'find-generic-password', '-w', '-s', browser + ' Safe Storage', '-a', browser],
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip() or 'cannot read %s Safe Storage from keychain' % browser)
    return proc.stdout.rstrip('\r\n')


def decrypt_value(key, host_key, encrypted_value):
    if encrypted_value[:3] not in (b'v10', b'v11'):
        return None
    proc = subprocess.run(
        ['openssl', 'enc', '-d', '-aes-128-cbc', '-K', key.hex(), '-iv', (b' ' * 16).hex(), '-nopad'],
        input=encrypted_value[3:], stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    if proc.returncode != 0:
        return None
    decrypted = proc.stdout
    if decrypted:
        pad = decrypted[-1]
        if 1 <= pad <= 16 and decrypted.endswith(bytes([pad]) * pad):
            decrypted = decrypted[:-pad]
    # Chrome prefixes the plaintext with SHA256(host_key)
    host_hash = hashlib.sha256(host_key.encode('utf8')).digest()
    if decrypted.startswith(host_hash):
        decrypted = decrypted[len(host_hash):]
    return decrypted.decode('utf-8', errors='replace')


def fetch_cookies(hostname, isChrome=True):
    if sys.platform != 'darwin':
        raise ValueError('This script only works on macOS')

    if isChrome:
        cookies_filepath = '~/Library/Application Support/Google/Chrome/Default/Cookies'
        browser = 'Chrome'
    else:
        cookies_filepath = '~/Library/Application Support/Chromium/Default/Cookies'
        browser = 'Chromium'

    password = get_safe_storage_password(browser)
    cookies_encrypt_key = hashlib.pbkdf2_hmac(
        'sha1', password.encode('utf8'), b'saltysalt', 1003, dklen=16)

    cookie_file_path = os.path.expanduser(cookies_filepath)
    print(cookie_file_path)
    print(hostname)
    with sqlite3.connect(cookie_file_path) as conn:
        cookies = dict()
        for domain in parse_domain(hostname):
            print(domain)
            for host_key, name, value, encrypted_value_hex in conn.execute(
                    'SELECT host_key, name, value, HEX(encrypted_value) FROM cookies WHERE host_key LIKE ?', (domain,)):
                if not value and encrypted_value_hex:
                    decrypted = decrypt_value(cookies_encrypt_key, host_key, binascii.unhexlify(encrypted_value_hex))
                    if decrypted is not None:
                        value = decrypted
                if value is not None:
                    cookies[name] = value
    return cookies


if __name__ == '__main__':
    cookies = fetch_cookies(sys.argv[1])
    for key in cookies:
        print(key + '=' + cookies[key])
