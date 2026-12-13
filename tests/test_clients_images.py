from pathlib import Path

from PIL import Image

from pipeline.clients.mock.images import MockImageClient


def test_generate_creates_file_with_correct_landscape_size(tmp_path: Path):
    client = MockImageClient()
    out_path = tmp_path / "scene.png"
    result = client.generate("A worker walking into a warehouse", out_path, model="mock-model")
    assert result == out_path
    assert out_path.exists()
    with Image.open(out_path) as img:
        assert img.size == (1280, 720)


def test_generate_vertical_aspect(tmp_path: Path):
    client = MockImageClient()
    out_path = tmp_path / "scene_vertical.png"
    client.generate("A hook scene", out_path, model="mock-model", aspect="9:16")
    with Image.open(out_path) as img:
        assert img.size == (720, 1280)


def test_generate_is_deterministic_for_same_prompt(tmp_path: Path):
    client = MockImageClient()
    out1 = tmp_path / "a.png"
    out2 = tmp_path / "b.png"
    client.generate("same prompt text", out1, model="mock-model")
    client.generate("same prompt text", out2, model="mock-model")
    with Image.open(out1) as img1, Image.open(out2) as img2:
        assert img1.getpixel((0, 0)) == img2.getpixel((0, 0))
