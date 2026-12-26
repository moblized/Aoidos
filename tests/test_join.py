import array
import json
import math
import shutil
import subprocess
import wave

import pytest

from aoidos.join import JoinError, Book, Chapter, join_book, load_book, main

pytestmark = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")), reason="needs ffmpeg"
)


def write_tone(path, frequency, seconds, rate=24000, channels=1):
    samples = array.array("h")
    for n in range(round(seconds * rate)):
        samples.extend([int(12000 * math.sin(2 * math.pi * frequency * n / rate))] * channels)
    with wave.open(str(path), "wb") as file:
        file.setnchannels(channels)
        file.setsampwidth(2)
        file.setframerate(rate)
        file.writeframes(samples.tobytes())


def write_book(folder, chapters, title="Test Book", author="Test Author"):
    """``chapters`` holds (title, base name) pairs."""
    manifest = {
        "title": title,
        "author": author,
        "chapters": [{"title": name, "file": f"{stem}.txt"} for name, stem in chapters],
    }
    (folder / "book.json").write_text(json.dumps(manifest), encoding="utf-8")


def probe(path):
    command = ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-show_chapters",
               "-of", "json", str(path)]
    return json.loads(subprocess.run(command, check=True, capture_output=True).stdout)


def decode(path, rate):
    command = ["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a", "-f", "s16le",
               "-ac", "1", "-ar", str(rate), "-"]
    result = subprocess.run(command, check=True, capture_output=True)
    assert result.stderr == b""
    return array.array("h", result.stdout)


def strength(samples, frequency, rate):
    """Amplitude of one frequency in ``samples``."""
    step = 2 * math.pi * frequency / rate
    real = sum(s * math.cos(step * n) for n, s in enumerate(samples))
    imaginary = sum(s * math.sin(step * n) for n, s in enumerate(samples))
    return 2 * math.hypot(real, imaginary) / len(samples)


def test_each_marker_sits_on_its_chapter_audio(tmp_path):
    rate = 24000
    # Lengths that do not fall on AAC frame boundaries.
    tones = [(400, 1.234), (800, 0.777), (1200, 2.001), (1600, 0.913)]
    for number, (frequency, seconds) in enumerate(tones, 1):
        write_tone(tmp_path / f"{number:03}.wav", frequency, seconds, rate)
    write_book(tmp_path, [(f"Chapter {n}", f"{n:03}") for n in range(1, 5)])
    output = tmp_path / "book.m4b"

    join_book(load_book(tmp_path), output, pause=0)

    chapters = probe(output)["chapters"]
    assert [c["tags"]["title"] for c in chapters] == [f"Chapter {n}" for n in range(1, 5)]
    expected = 0.0
    for chapter, (_, seconds) in zip(chapters, tones):
        assert float(chapter["start_time"]) == pytest.approx(expected, abs=0.002)
        expected += seconds
        assert float(chapter["end_time"]) == pytest.approx(expected, abs=0.002)

    audio = decode(output, rate)
    window = rate // 50  # 20 ms
    margin = rate // 100  # the encoder smears a tone change over a few ms
    for index, (frequency, _) in enumerate(tones):
        start = round(float(chapters[index]["start_time"]) * rate)
        after = audio[start + margin:start + margin + window]
        assert strength(after, frequency, rate) > 8000
        if index:
            before = audio[start - margin - window:start - margin]
            assert strength(before, tones[index - 1][0], rate) > 8000
            assert strength(before, frequency, rate) < 2000


def test_metadata_and_cover(tmp_path):
    write_tone(tmp_path / "001.wav", 440, 0.5)
    title, author = "Tea; or = #1 \\ Café", "Zoë O'Hara"
    write_book(tmp_path, [("One = 1; #a \\", "001")], title, author)
    cover = tmp_path / "cover.png"
    subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=red:s=64x64",
                    "-frames:v", "1", str(cover)], check=True)
    output = tmp_path / "book.m4b"

    join_book(load_book(tmp_path), output, cover=cover)

    info = probe(output)
    tags = info["format"]["tags"]
    assert (tags["title"], tags["artist"], tags["album"]) == (title, author, title)
    assert tags["media_type"] == "2"
    assert info["chapters"][0]["tags"]["title"].rstrip(" ") == "One = 1; #a \\"
    pictures = [s for s in info["streams"] if s["disposition"]["attached_pic"]]
    assert [(p["codec_name"], p["width"]) for p in pictures] == [("png", 64)]


def test_mixed_formats_keep_every_marker_in_place(tmp_path):
    write_tone(tmp_path / "001.wav", 440, 1.0, rate=16000)
    write_tone(tmp_path / "002.wav", 440, 1.0, rate=44100, channels=2)
    write_tone(tmp_path / "003.wav", 440, 1.0, rate=22050)
    write_book(tmp_path, [("A", "001"), ("B", "002"), ("C", "003")])
    output = tmp_path / "book.m4b"

    join_book(load_book(tmp_path), output, pause=0)

    info = probe(output)
    starts = [float(c["start_time"]) for c in info["chapters"]]
    assert starts == pytest.approx([0, 1, 2], abs=0.002)
    audio = next(s for s in info["streams"] if s["codec_type"] == "audio")
    assert (audio["codec_name"], audio["sample_rate"], audio["channels"]) == ("aac", "44100", 2)


def test_pause_goes_between_chapters_only(tmp_path):
    rate = 24000
    write_tone(tmp_path / "001.wav", 400, 1.0, rate)
    write_tone(tmp_path / "002.wav", 800, 1.0, rate)
    write_book(tmp_path, [("One", "001"), ("Two", "002")])
    output = tmp_path / "book.m4b"

    join_book(load_book(tmp_path), output)  # the default pause is 1.5 seconds

    info = probe(output)
    starts = [float(c["start_time"]) for c in info["chapters"]]
    assert starts == pytest.approx([0, 2.5], abs=0.002)
    assert float(info["format"]["duration"]) == pytest.approx(3.5, abs=0.05)
    audio = decode(output, rate)
    assert max(map(abs, audio[round(1.1 * rate):round(2.4 * rate)])) < 100
    assert strength(audio[round(2.51 * rate):round(2.53 * rate)], 800, rate) > 8000


@pytest.mark.parametrize("pause", [-1, 61, float("nan")])
def test_pause_must_be_sensible(tmp_path, pause):
    book = Book("T", "A", [Chapter("One", tmp_path / "001.wav")])
    with pytest.raises(JoinError, match="pause"):
        join_book(book, tmp_path / "book.m4b", pause=pause)


def test_chapters_follow_book_order_not_file_names(tmp_path):
    write_tone(tmp_path / "a.wav", 440, 0.5)
    write_tone(tmp_path / "b.wav", 440, 0.3)
    write_book(tmp_path, [("First", "b"), ("Second", "a")])
    markers = join_book(load_book(tmp_path), tmp_path / "book.m4b", pause=0)
    assert [(m.title, m.start) for m in markers] == [("First", 0), ("Second", 7200)]


def test_missing_audio_names_the_chapter(tmp_path):
    write_book(tmp_path, [("One", "001")])
    with pytest.raises(JoinError, match="001"):
        load_book(tmp_path)


def test_failed_join_leaves_nothing_behind(tmp_path):
    write_tone(tmp_path / "001.wav", 440, 0.5)
    write_tone(tmp_path / "002.wav", 440, 0)
    chapters = [Chapter("One", tmp_path / "001.wav"), Chapter("Two", tmp_path / "002.wav")]
    out = tmp_path / "out"
    with pytest.raises(JoinError, match="002.wav"):
        join_book(Book("T", "A", chapters), out / "book.m4b")
    assert list(out.iterdir()) == []


def test_existing_output_is_kept_unless_overwrite(tmp_path):
    write_tone(tmp_path / "001.wav", 440, 0.2)
    write_book(tmp_path, [("One", "001")])
    output = tmp_path / "book.m4b"
    output.write_bytes(b"keep me")
    with pytest.raises(JoinError, match="already exists"):
        join_book(load_book(tmp_path), output)
    assert output.read_bytes() == b"keep me"
    join_book(load_book(tmp_path), output, overwrite=True)
    assert probe(output)["chapters"]


def test_cover_must_be_an_image(tmp_path):
    write_tone(tmp_path / "001.wav", 440, 0.2)
    write_book(tmp_path, [("One", "001")])
    cover = tmp_path / "cover.jpg"
    cover.write_text("not an image")
    with pytest.raises(JoinError, match="JPEG or PNG"):
        join_book(load_book(tmp_path), tmp_path / "book.m4b", cover=cover)


def test_command_line(tmp_path, capsys):
    write_tone(tmp_path / "001.wav", 440, 0.2)
    write_book(tmp_path, [("One", "001")])
    assert main([str(tmp_path), "-o", str(tmp_path / "book.m4b")]) == 0
    assert "1 chapters" in capsys.readouterr().out
    assert main([str(tmp_path / "nowhere"), "-o", str(tmp_path / "x.m4b")]) == 1
    assert "book.json" in capsys.readouterr().err
