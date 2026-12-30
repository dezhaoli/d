#!/usr/bin/env python3
import hashlib
import os
import shutil
import sqlite3
import subprocess
import sys
import tempfile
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


def decrypt_mac_value(key, encrypted_value):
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
    return decrypted


def make_mac_decryptor(browser):
    password = get_safe_storage_password(browser)
    key = hashlib.pbkdf2_hmac('sha1', password.encode('utf8'), b'saltysalt', 1003, dklen=16)
    return lambda host_key, encrypted_value: decrypt_mac_value(key, encrypted_value)


def make_windows_decryptor(user_data_dir):
    import base64
    import json
    try:
        import win32crypt
        from Cryptodome.Cipher import AES
    except ImportError as e:
        raise RuntimeError('Windows cookie decryption requires pywin32 and pycryptodomex: %s' % e)

    with open(os.path.join(user_data_dir, 'Local State'), 'r') as f:
        encrypted_key = json.load(f)['os_crypt']['encrypted_key']
    decrypted_key = win32crypt.CryptUnprotectData(base64.b64decode(encrypted_key)[5:], None, None, None, 0)[1]

    def decrypt(host_key, encrypted_value):
        try:
            if encrypted_value[:3] not in (b'v10', b'v11'):
                raise ValueError('unsupported cookie encryption')
            cipher = AES.new(decrypted_key, AES.MODE_GCM, nonce=encrypted_value[3:3 + 12])
            return cipher.decrypt_and_verify(encrypted_value[3 + 12:-16], encrypted_value[-16:])
        except Exception:
            return win32crypt.CryptUnprotectData(encrypted_value, None, None, None, 0)[1]

    return decrypt


def decode_value(host_key, value):
    if isinstance(value, str):
        return value
    # Chrome prefixes the plaintext with SHA256(host_key)
    host_hash = hashlib.sha256(host_key.encode('utf8')).digest()
    if value.startswith(host_hash):
        value = value[len(host_hash):]
    return value.decode('utf-8', errors='replace')


def fetch_cookies(hostname, isChrome=True):
    if sys.platform == 'darwin':
        if isChrome:
            cookies_filepath = os.path.expanduser('~/Library/Application Support/Google/Chrome/Default/Cookies')
            browser = 'Chrome'
        else:
            cookies_filepath = os.path.expanduser('~/Library/Application Support/Chromium/Default/Cookies')
            browser = 'Chromium'
        decrypt = make_mac_decryptor(browser)
        temp_dir = None
    elif sys.platform == 'win32':
        local_app_data = os.environ.get('LOCALAPPDATA') or os.path.expandvars(r'%USERPROFILE%\AppData\Local')
        if isChrome:
            user_data_dir = os.path.join(local_app_data, 'Google', 'Chrome', 'User Data')
        else:
            user_data_dir = os.path.join(local_app_data, 'Chromium', 'User Data')
        cookies_filepath = os.path.join(user_data_dir, 'Default', 'Network', 'Cookies')
        decrypt = make_windows_decryptor(user_data_dir)
        temp_dir = tempfile.TemporaryDirectory()
        cookie_file_path = os.path.join(temp_dir.name, 'Cookies')
        shutil.copyfile(cookies_filepath, cookie_file_path)
    else:
        raise ValueError('This script only works on macOS and Windows/WSL')

    if sys.platform == 'darwin':
        cookie_file_path = cookies_filepath

    print(cookie_file_path)
    print(hostname)
    cookies = dict()
    try:
        with sqlite3.connect(cookie_file_path) as conn:
            for domain in parse_domain(hostname):
                print(domain)
                for host_key, name, value, encrypted_value in conn.execute(
                        'SELECT host_key, name, value, encrypted_value FROM cookies WHERE host_key LIKE ?', (domain,)):
                    if not value and encrypted_value:
                        decrypted = decrypt(host_key, encrypted_value)
                        if decrypted is not None:
                            value = decode_value(host_key, decrypted)
                    if value is not None:
                        cookies[name] = decode_value(host_key, value) if isinstance(value, bytes) else value
    finally:
        if temp_dir is not None:
            temp_dir.cleanup()
    return cookies


if __name__ == '__main__':
    cookies = fetch_cookies(sys.argv[1])
    for key in cookies:
        print(key + '=' + cookies[key])
