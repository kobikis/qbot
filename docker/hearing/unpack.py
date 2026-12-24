"""What the hearing container runs (docker/hearing.Dockerfile, qbot#96): one audio file on stdin,
its sound on stdout as raw samples (16 kHz, one channel, signed 16-bit little-endian), nothing
else. Audio decoders read whatever a file says it is, so they run here, with no network, no file
and no secret to reach. Exit 3: not audio it can read. Exit 4: longer than the limit it was given
(in seconds, its one argument)."""

import io
import sys

import av
from av.audio.resampler import AudioResampler

RATE = 16_000
MAX_FILE = 25 * 1024 * 1024


def main() -> int:
    left = int(sys.argv[1]) * RATE
    data = sys.stdin.buffer.read(MAX_FILE + 1)
    if not data or len(data) > MAX_FILE:
        return 3
    out = sys.stdout.buffer
    try:
        with av.open(io.BytesIO(data), mode="r") as container:
            resampler = AudioResampler(format="s16", layout="mono", rate=RATE)
            stream = container.streams.audio[0]
            for frame in container.decode(stream):
                for sound in resampler.resample(frame):
                    left -= sound.samples
                    if left < 0:
                        return 4
                    out.write(bytes(sound.planes[0])[: sound.samples * 2])
            for sound in resampler.resample(None):
                out.write(bytes(sound.planes[0])[: sound.samples * 2])
    except av.FFmpegError, IndexError, ValueError:
        return 3
    out.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
