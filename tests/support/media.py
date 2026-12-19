"""The leading bytes of real media files, enough for qbot's type check, for tests."""

# A PNG's signature, then some pixels.
PNG = bytes([0x89, 0x50, 0x4E, 0x47, 0x0D, 0x0A, 0x1A, 0x0A]) + b"pixels"
JPEG = bytes([0xFF, 0xD8, 0xFF, 0xE0]) + b"jpeg"
# An Ogg stream's first page marker.
OGG = b"OggS" + bytes(20)
# An ISO media file: a box whose type is `ftyp` four bytes in.
MP4 = bytes([0, 0, 0, 0x18]) + b"ftypmp42" + bytes(12)
