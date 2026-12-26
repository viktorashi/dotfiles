import importlib.util
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parents[1] / "wsl-storage.py"
spec = importlib.util.spec_from_file_location("wsl_storage", SCRIPT)
storage = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = storage
spec.loader.exec_module(storage)


class StorageTests(unittest.TestCase):
    def snapshot(self, image=200, loop=200, xfs=200, root=1024, block=4096):
        return storage.Snapshot(
            image=Path("/tmp/fake-image"),
            mountpoint=Path("/tmp/fake-mount"),
            loop_device="/dev/loop9",
            image_bytes=image * storage.GIB,
            image_allocated_bytes=image * storage.GIB,
            loop_bytes=loop * storage.GIB,
            xfs_bytes=xfs * storage.GIB,
            xfs_block_bytes=block,
            root_bytes=root * storage.GIB,
        )

    def test_sizes_are_positive_whole_gib(self):
        self.assertEqual(storage.positive_gib(200, "size"), 200 * storage.GIB)
        for value in (0, -1, True, 1.5, "200", 2**63):
            with self.subTest(value=value), self.assertRaises(ValueError):
                storage.positive_gib(value, "size")

    def test_rejects_malformed_and_oversized_config(self):
        config = {
            "machine": "example",
            "wsl": {
                "distribution": "example",
                "windows_drive": "C",
                "virtual_size_gib": 1024,
            },
            "fast_cow": {
                "image": "/tmp/image",
                "mountpoint": "/tmp/mount",
                "virtual_size_gib": 200,
            },
        }
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.json"
            path.write_text(json.dumps(config))
            self.assertEqual(storage.read_config(path), config)
            config["fast_cow"]["virtual_size_gib"] = 1024
            path.write_text(json.dumps(config))
            with self.assertRaises(ValueError):
                storage.read_config(path)
            config["fast_cow"]["virtual_size_gib"] = 200
            config["fast_cow"]["image"] = "relative-image"
            path.write_text(json.dumps(config))
            with self.assertRaises(ValueError):
                storage.read_config(path)

    def test_idempotence_and_interrupted_growth(self):
        target = 201 * storage.GIB
        self.assertEqual(
            storage.growth_plan(self.snapshot(), 200 * storage.GIB),
            (False, False, False),
        )
        self.assertEqual(
            storage.growth_plan(self.snapshot(), target), (True, True, True)
        )
        self.assertEqual(
            storage.growth_plan(self.snapshot(image=201), target), (False, True, True)
        )
        self.assertEqual(
            storage.growth_plan(self.snapshot(image=201, loop=201), target),
            (False, False, True),
        )
        self.assertEqual(
            storage.growth_plan(self.snapshot(image=201, loop=201, xfs=201), target),
            (False, False, False),
        )

    def test_shrink_and_inconsistent_geometry_are_refused(self):
        with self.assertRaisesRegex(ValueError, "shrink"):
            storage.growth_plan(self.snapshot(), 199 * storage.GIB)
        for snapshot in (
            self.snapshot(image=199),
            self.snapshot(loop=199),
            self.snapshot(block=0),
        ):
            with self.subTest(snapshot=snapshot), self.assertRaises(ValueError):
                storage.growth_plan(snapshot, 201 * storage.GIB)
        with self.assertRaisesRegex(ValueError, "fit inside"):
            storage.growth_plan(self.snapshot(root=201), 201 * storage.GIB)
        with self.assertRaisesRegex(ValueError, "aligned"):
            storage.growth_plan(self.snapshot(), 201 * storage.GIB + 1)

    def test_wrong_machine_is_rejected_before_touching_image(self):
        config = {
            "machine": "not-this-machine",
            "wsl": {"distribution": "archlinux"},
            "fast_cow": {"image": "/does/not/exist", "mountpoint": "/does/not/exist"},
        }
        with self.assertRaisesRegex(ValueError, "hostname"):
            storage.inspect(config)

    def test_shrink_never_calls_truncate_or_privileged_commands(self):
        with tempfile.TemporaryDirectory() as directory:
            image = Path(directory) / "image"
            image.write_bytes(b"sentinel")
            config = {"fast_cow": {"image": str(image), "virtual_size_gib": 1}}
            snapshot = self.snapshot(image=2, loop=2, xfs=2)
            with (
                mock.patch.object(storage, "inspect", return_value=snapshot),
                mock.patch.object(storage.os, "ftruncate") as truncate,
                mock.patch.object(storage, "privileged") as privileged,
            ):
                with self.assertRaisesRegex(ValueError, "shrink"):
                    storage.grow(config)
                truncate.assert_not_called()
                privileged.assert_not_called()
            self.assertEqual(image.read_bytes(), b"sentinel")


if __name__ == "__main__":
    unittest.main()
