#!/bin/sh
# Regenerates the small media files of backend/tests/fixtures/media with the pinned FFmpeg image of
# backend/Dockerfile. Every file comes from FFmpeg's built-in test sources: no third-party content and no
# personal data. Encoding is single-threaded and "bitexact" (no encoder version or creation time), so a rerun
# gives the same files. The tests rely on the properties listed in backend/tests/fixtures/media/README.md.
#
# Usage: scripts/make-test-media.sh     (needs Docker and python3; commit the result)
set -eu

FFMPEG_IMAGE="mwader/static-ffmpeg:9.1@sha256:dd09509d8c2152bfa601c8c20e3dd166bde906d37951b9f7e8bbd922267f5ac9"
repo_root="$(cd "$(dirname "$0")/.." && pwd)"
out="$repo_root/backend/tests/fixtures/media"
mkdir -p "$out"

tool() {
    # tool ffmpeg|ffprobe ARGS...: run the pinned binary without a network, on the fixtures directory.
    binary="$1"
    shift
    docker run --rm --network none --user "$(id -u):$(id -g)" -v "$out:/media" -w /media \
        --entrypoint "/$binary" "$FFMPEG_IMAGE" -hide_banner -loglevel error "$@"
}

# Two clips of 2 s, 320x240, 30 fps, H.264 + stereo AAC.
tool ffmpeg -nostdin -y \
    -f lavfi -i "testsrc2=size=320x240:rate=30:duration=2" \
    -f lavfi -i "sine=frequency=440:sample_rate=48000:duration=2" \
    -c:v libx264 -preset medium -crf 30 -pix_fmt yuv420p -threads 1 \
    -c:a aac -b:a 64k -ac 2 \
    -fflags +bitexact -flags:v +bitexact -flags:a +bitexact -map_metadata -1 -movflags +faststart \
    clip_a.mp4
tool ffmpeg -nostdin -y \
    -f lavfi -i "smptebars=size=320x240:rate=30:duration=2" \
    -f lavfi -i "sine=frequency=660:sample_rate=48000:duration=2" \
    -c:v libx264 -preset medium -crf 30 -pix_fmt yuv420p -threads 1 \
    -c:a aac -b:a 64k -ac 2 \
    -fflags +bitexact -flags:v +bitexact -flags:a +bitexact -map_metadata -1 -movflags +faststart \
    clip_b.mp4
# clip_a with a display matrix rotating it 90 degrees: shown as 240x320 (portrait).
tool ffmpeg -nostdin -y -display_rotation:v:0 90 -i clip_a.mp4 -c copy \
    -fflags +bitexact -map_metadata -1 -movflags +faststart \
    clip_rotated.mp4
# One H.264 stream that grows mid-way: 1 s at 160x120, then 1 s at 320x240 (new sequence parameters). The probe
# reads only the first size; the decode meets the second. No B-frames, so that the raw streams join cleanly.
for size in 160x120 320x240; do
    tool ffmpeg -nostdin -y -f lavfi -i "testsrc2=size=$size:rate=30:duration=1" \
        -c:v libx264 -preset medium -crf 30 -bf 0 -pix_fmt yuv420p -threads 1 \
        -fflags +bitexact -flags:v +bitexact -map_metadata -1 -f h264 "switch_$size.h264"
done
cat "$out/switch_160x120.h264" "$out/switch_320x240.h264" > "$out/switch.h264"
tool ffmpeg -nostdin -y -framerate 30 -f h264 -i switch.h264 -c copy \
    -fflags +bitexact -map_metadata -1 -movflags +faststart \
    clip_size_switch.mp4
rm "$out/switch_160x120.h264" "$out/switch_320x240.h264" "$out/switch.h264"
# 6 s at 1920x1080 and 10 fps, H.264, no audio: the smallest clip that meets the Adobe Stock video rules
# (duration 5-60 s, H.264, at least 1920x1080). smptebars compresses to almost nothing.
tool ffmpeg -nostdin -y -f lavfi -i "smptebars=size=1920x1080:rate=10:duration=6" \
    -c:v libx264 -preset medium -crf 40 -pix_fmt yuv420p -threads 1 \
    -fflags +bitexact -flags:v +bitexact -map_metadata -1 -movflags +faststart \
    clip_stock_1080p.mp4
# What a phone writes: clip_rotated with the place (in both spellings), the make and the model, the time, a name on
# the picture track and a data track of its own (a timecode). The place is the National Monument in Jakarta.
tool ffmpeg -nostdin -y -i clip_rotated.mp4 -c copy \
    -metadata location="-06.1754+106.8272+010/" \
    -metadata com.apple.quicktime.location.ISO6709="-06.1754+106.8272+010/" \
    -metadata make="HP Contoh" -metadata model="HP Contoh 15" -metadata creation_time=2026-12-31T10:00:00Z \
    -metadata:s:v:0 handler_name="RAHASIA-TEMPAT" -timecode 10:00:00:00 \
    -fflags +bitexact -movflags use_metadata_tags \
    clip_phone.mov
# A trim that only hides, as phones and lossless cutters make it: 2 s of a clip of 10 s, whose one whole picture is
# its first. An edit list says what is shown; the 8 s before it are still in the file.
tool ffmpeg -nostdin -y -f lavfi -i "testsrc2=size=160x120:rate=10:duration=10" \
    -c:v libx264 -preset medium -crf 40 -g 100 -keyint_min 100 -sc_threshold 0 -pix_fmt yuv420p -threads 1 \
    -fflags +bitexact -flags:v +bitexact -map_metadata -1 whole.mp4
tool ffmpeg -nostdin -y -ss 8 -i whole.mp4 -c copy -fflags +bitexact -map_metadata -1 -movflags +faststart \
    clip_trimmed.mp4
rm "$out/whole.mp4"
# clip_b with a second sound that goes on for 4 s after the film, as editors with several tracks write it.
tool ffmpeg -nostdin -y -i clip_b.mp4 -f lavfi -i "sine=frequency=220:sample_rate=48000:duration=6" \
    -map 0:v -map 0:a -map 1:a -c copy -c:a:1 aac -b:a:1 16k -ac:a:1 1 \
    -fflags +bitexact -flags:a +bitexact -map_metadata -1 -movflags +faststart \
    clip_two_sounds.mov
# A 64x48 PNG.
tool ffmpeg -nostdin -y -f lavfi -i "testsrc2=size=64x48:rate=1" -frames:v 1 \
    -fflags +bitexact -flags:v +bitexact -map_metadata -1 \
    photo.png
# An 80x40 JPEG whose EXIF orientation (6: rotate 90 degrees clockwise) makes it 40x80 on screen.
tool ffmpeg -nostdin -y -f lavfi -i "testsrc2=size=80x40:rate=1" -frames:v 1 -q:v 4 \
    -fflags +bitexact -flags:v +bitexact -map_metadata -1 \
    photo_plain.jpg
python3 - "$out/photo_plain.jpg" "$out/photo_rotated.jpg" <<'PYTHON'
import struct
import sys

source, target = sys.argv[1], sys.argv[2]
with open(source, "rb") as handle:
    data = handle.read()
if data[:2] != b"\xff\xd8":
    sys.exit("not a JPEG")
# A big-endian TIFF header and one IFD entry: Orientation (0x0112), SHORT, value 6.
tiff = b"MM\x00\x2a" + struct.pack(">IH", 8, 1) + struct.pack(">HHIHH", 0x0112, 3, 1, 6, 0) + struct.pack(">I", 0)
payload = b"Exif\x00\x00" + tiff
with open(target, "wb") as handle:
    handle.write(data[:2] + b"\xff\xe1" + struct.pack(">H", len(payload) + 2) + payload + data[2:])
PYTHON
rm "$out/photo_plain.jpg"
# 2 s of stereo MP3, no ID3 tag.
tool ffmpeg -nostdin -y -f lavfi -i "sine=frequency=330:sample_rate=44100:duration=2" \
    -c:a libmp3lame -b:a 64k -ac 2 -id3v2_version 0 \
    -fflags +bitexact -flags:a +bitexact -map_metadata -1 \
    music.mp3

for file in clip_a.mp4 clip_b.mp4 clip_rotated.mp4 clip_size_switch.mp4 clip_stock_1080p.mp4 clip_phone.mov \
    clip_trimmed.mp4 clip_two_sounds.mov photo.png photo_rotated.jpg music.mp3; do
    printf '%s\t%s bytes\t' "$file" "$(wc -c < "$out/$file" | tr -d ' ')"
    tool ffprobe -show_entries stream=codec_name,width,height:stream_side_data=rotation:format=duration \
        -of compact=p=0:nk=1 "$file" | tr '\n' ' '
    echo
done
