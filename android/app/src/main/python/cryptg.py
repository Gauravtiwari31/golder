"""Telethon looks for `cryptg`, which has no Android build. TgCrypto does the same job in C."""
import tgcrypto


def encrypt_ige(plain, key, iv):
    return tgcrypto.ige256_encrypt(bytes(plain), bytes(key), bytes(iv))


def decrypt_ige(cipher, key, iv):
    return tgcrypto.ige256_decrypt(bytes(cipher), bytes(key), bytes(iv))
