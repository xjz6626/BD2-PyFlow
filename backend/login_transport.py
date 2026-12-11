"""Distributable game cipher adapter. No developer token or installed client."""
from neon_auth import load_protocol, encrypt_payload, decrypt_payload

# APIClient historically imports this name. Resolve lazily so /login also works
# when a source checkout has not yet prepared its application parameters.
FIXED_KEY = None


def encrypt_data(data, key=None):
    return encrypt_payload(data, key or load_protocol()['game_fixed_key'])


def decrypt_data(data, key=None):
    return decrypt_payload(data, key or load_protocol()['game_fixed_key'])
