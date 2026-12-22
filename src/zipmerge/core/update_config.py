"""Public trust binding for the free Windows distribution. No signing keys."""

UPDATE_CONFIG = dict(
    base="https://audioforge-1306764824.cos.ap-shanghai.myqcloud.com/zipmerge/updates/",
    public_blob=(
        "4543533120000000DA6C62A07FBF17B85B3A0CA9C0C2BD85464694392AF40758477EE818C8243324"
        "D434BB32E5476C62C0E6AF3568F35BC961D841638F638A566AE76CD384FB470F"
    ),
    max_bytes=268435456,
    major=1,
    include_zero_major=True,
)
