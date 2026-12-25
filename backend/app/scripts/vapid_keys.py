"""Generate a Web Push (VAPID) key pair: ``python -m app.scripts.vapid_keys``.

Prints the two values for WEBPUSH_VAPID_PUBLIC_KEY and WEBPUSH_VAPID_PRIVATE_KEY (URL-safe base64,
the format browsers and ``pywebpush`` expect). Keep the private key in your secret store; changing
the pair invalidates every existing browser subscription.
"""

from cryptography.hazmat.primitives import serialization
from py_vapid import Vapid02
from py_vapid.utils import b64urlencode


def generate() -> tuple[str, str]:
    vapid = Vapid02()
    vapid.generate_keys()
    public = vapid.public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    private = vapid.private_key.private_numbers().private_value.to_bytes(32, "big")
    return b64urlencode(public), b64urlencode(private)


if __name__ == "__main__":
    pub, priv = generate()
    print(f"WEBPUSH_VAPID_PUBLIC_KEY={pub}")
    print(f"WEBPUSH_VAPID_PRIVATE_KEY={priv}")
