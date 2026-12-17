"""QR photo decoding; the payload is only parsed, never fetched."""

import cv2
import numpy as np

MAX_BYTES = 10_000_000


def decode_qr(data: bytes) -> str | None:
    """Return the text of the first QR code in an image, or None."""
    if len(data) > MAX_BYTES:
        return None
    image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_GRAYSCALE)
    if image is None:
        return None
    detector = cv2.QRCodeDetector()
    for candidate in (
        image,
        cv2.resize(image, None, fx=2, fy=2),
        cv2.bitwise_not(image),
    ):
        text, _, _ = detector.detectAndDecode(candidate)
        if text:
            return text
    return None
