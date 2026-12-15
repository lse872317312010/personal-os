"""Opt-in Linux test with the real, pinned project tools and an empty local rclone root."""
import os
import re
import subprocess
import sys
import time
import unittest
from pathlib import Path

from ecosystem.archive import blob
from ecosystem.core import Registry, decode, encode
from ecosystem.tests.test_registry import Local
from integrations import media_archive as media


@unittest.skipUnless(sys.platform == "linux" and os.getenv("MOTION_ROOT") and
                     os.getenv("POCKET_NAS_ROOT"), "opt-in Linux media and rclone tools")
class LocalRoundTrip(Local):
    def test_timed_out_publish_then_check_attempt_download_and_review(self):
        studio = Path(os.environ["MOTION_ROOT"])
        pocket = Path(os.environ["POCKET_NAS_ROOT"])
        render, drive, restored, scripts = (self.home / name for name in
                                            ("render", "drive", "restored", "scripts"))
        for folder in (render, drive, restored, scripts):
            folder.mkdir()
        (scripts / "assemble.py").write_bytes(blob(studio, media.ASSEMBLY, "assemble.py", 10))
        for name in ("names", "commit", "inbox", "reader", "upload", "verify", "download"):
            script = "drive_" + name + ".py"
            (scripts / script).write_bytes(blob(pocket, media.VERIFY, "scripts/" + script, 10))
        env = dict(PATH=os.environ["PATH"], PYTHONUTF8="1", HOME=str(self.home),
                   TMPDIR=str(self.home), RCLONE_CONFIG=os.devnull)

        def run(*args, code=0):
            proc = subprocess.run(args, capture_output=True, cwd=self.home, env=env,
                                  stdin=subprocess.DEVNULL, timeout=30)
            self.assertEqual(proc.returncode, code, proc.stderr)
            return proc

        def native(script, *args, code=0):
            return run(sys.executable, "-B", scripts / ("drive_" + script + ".py"), *args, code=code)

        shots = []
        for color, motion in (("red", "push"), ("blue", "hold")):
            source = render / (color + ".png")
            run("ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "color=c=" + color +
                ":s=480x270,drawbox=x=120:y=55:w=125:h=110:c=white:t=8",
                "-frames:v", "1", "-threads", "1", source)
            shots.append(dict(id=color, source=str(source), motion=motion, frames=24,
                              subtitle=color.title()))
        tone = render / "tone.wav"
        run("ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i",
            "sine=frequency=440:duration=0.6:sample_rate=48000", tone)
        shots[0]["audio"] = str(tone)
        timeline = render / "timeline.json"
        timeline.write_bytes(encode(dict(size=[320, 180], fps=24, shots=shots)))
        run(sys.executable, "-B", scripts / "assemble.py", timeline)
        native("inbox", drive, "--once")
        def publish(source, destination, reports, expected):
            # Deliberately withhold the publisher. Establish that staging did finish
            # before the one-shot client exited without confirmation.
            wait = native("upload", source, drive, "--timeout", "3", code=1)
            token = re.search(rb"Upload attempt: ([0-9a-f]{32})", wait.stderr)[1].decode()
            self.assertTrue((drive / "incoming" / token / "request.json").is_file())
            self.assertFalse((drive / "receipts" / (token + ".json")).exists())
            native("inbox", drive, "--once")
            for _ in range(2):
                check = native("upload", source, drive, "--check-attempt", token, "--timeout", "10")
                self.assertEqual(check.stdout.decode().strip(), expected)
            report = native("verify", source, drive, token).stdout
            (reports / (source.name + ".verify.json")).write_bytes(report)
            native("download", drive, token, destination)
            self.assertEqual((destination / expected).read_bytes(), source.read_bytes())
            return token

        attempts = [publish(render / name, restored, self.home, name) for name in media.FILES]
        self.assertEqual(len(list((drive / "receipts").glob("*.json"))), 2)
        self.assertEqual(len(list((drive / "files").iterdir())), 2)
        self.assertFalse(list((drive / "incoming").iterdir()))
        streams = decode(run("ffprobe", "-v", "error", "-count_frames", "-show_streams", "-of",
                             "json", restored / "episode.mp4").stdout)["streams"]
        video, audio = streams
        self.assertEqual((video["codec_name"], video["width"], video["height"],
                          video["avg_frame_rate"], video["nb_read_frames"]),
                         ("h264", 320, 180, "24/1", "48"))
        self.assertEqual((audio["codec_name"], audio["sample_rate"], audio["channels"]),
                         ("aac", "48000", 1))
        self.assertEqual((restored / "episode.srt").read_text(),
                         "1\n00:00:00,000 --> 00:00:01,000\nRed\n\n"
                         "2\n00:00:01,000 --> 00:00:02,000\nBlue\n")
        deadline = time.monotonic() + 10
        receipt = media.register(self.reg, timeline, render, restored, self.home, "roundtrip", deadline)
        self.assertTrue(media.review(self.reg, receipt["asset"], restored, deadline)["bytes_match"])

        saved, fresh = self.home / "snapshot", self.home / "fresh"
        pin = self.cli("snapshot", "save", saved)["sha256"]
        self.cli("snapshot", "restore", saved, "--sha256", pin, "--to", fresh)
        recovered = Registry(fresh, readonly=True)
        self.addCleanup(recovered.db.close)
        status = media.status(recovered, "roundtrip")
        self.assertEqual(status["registration"], receipt)
        self.assertEqual([r["attempt"] for r in status["reports"]], attempts)
        self.assertIsNone(status["bytes_match"])
        second = self.home / "second"
        second.mkdir()
        for report in status["reports"]:
            native("download", drive, report["attempt"], second)
        check = media.review(recovered, receipt["asset"], second, time.monotonic() + 10)
        self.assertTrue(check["bytes_match"])
        self.assertFalse(check["device_verified"])
        self.assertEqual(len(list((drive / "receipts").glob("*.json"))), 2)

        # An editor changes only the subtitle. Reuse the first video upload.
        edit = self.home / "edit"
        edit.mkdir()
        shots[0]["subtitle"] = "Crimson"
        revised = edit / "timeline.json"
        revised.write_bytes(encode(dict(size=[320, 180], fps=24, shots=shots)))
        video, subtitle = media.FILES
        (edit / video).write_bytes((render / video).read_bytes())
        (edit / subtitle).write_bytes((render / subtitle).read_bytes().replace(b"Red", b"Crimson"))
        (edit / (video + ".verify.json")).write_bytes(
            native("verify", edit / video, drive, attempts[0]).stdout)
        changed = publish(edit / subtitle, second, edit, "episode (2).srt")
        deadline = time.monotonic() + 10
        copy = media.register(self.reg, revised, edit, second, edit, "edit", deadline,
                              reported_names=True)
        self.assertEqual([r["attempt"] for r in media.status(self.reg, "edit")["reports"]],
                         [attempts[0], changed])
        self.assertNotEqual(copy["export"], receipt["export"])
        self.assertTrue(media.review(self.reg, copy["asset"], second, deadline,
                                     reported_names=True)["bytes_match"])
        self.assertTrue(media.review(recovered, receipt["asset"], second, deadline)["bytes_match"])
        self.assertEqual(len(list((drive / "receipts").glob("*.json"))), 3)
