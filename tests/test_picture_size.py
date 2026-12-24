"""A picture attachment carries its pixel size to the browser, which gives the
picture its final shape in the chat before the file has loaded."""

from PIL import Image

from app.ui_layer.components.types import Attachment, ChatMessage
from app.utils.picture_size import picture_size


def test_a_picture_reports_its_size(tmp_path):
    path = tmp_path / "wide.png"
    Image.new("RGB", (300, 100), "white").save(path)
    assert picture_size(path, "image/png") == (300, 100)


def test_a_photo_its_camera_turned_reports_the_size_it_is_shown_at(tmp_path):
    path = tmp_path / "phone.jpg"
    image = Image.new("RGB", (400, 300), "white")
    exif = image.getexif()
    exif[0x0112] = 6  # "rotate 90 degrees to show"
    image.save(path, exif=exif)
    assert picture_size(path, "image/jpeg") == (300, 400)


def test_a_new_version_of_a_file_is_read_again(tmp_path):
    path = tmp_path / "chart.png"
    Image.new("RGB", (300, 100), "white").save(path)
    assert picture_size(path, "image/png") == (300, 100)
    Image.new("RGB", (640, 480), "white").save(path)
    assert picture_size(path, "image/png") == (640, 480)


def test_anything_else_has_no_size(tmp_path):
    notes = tmp_path / "notes.txt"
    notes.write_text("hello")
    broken = tmp_path / "broken.png"
    broken.write_text("not a picture")
    assert picture_size(notes, "text/plain") == (0, 0)
    assert picture_size(notes, "video/mp4") == (0, 0)
    assert picture_size(broken, "image/png") == (0, 0)
    assert picture_size(tmp_path / "missing.png", "image/png") == (0, 0)
    assert picture_size(tmp_path, "image/png") == (0, 0)


def _sent(attachment: Attachment) -> dict:
    message = ChatMessage(
        sender="Agent", content="Here.", style="agent", attachments=[attachment]
    )
    return message.to_dict()["attachments"][0]


def test_the_size_reaches_the_browser_only_when_known():
    picture = Attachment(
        name="a.png",
        path="a.png",
        type="image/png",
        size=3,
        url="/x",
        width=300,
        height=100,
    )
    document = Attachment(
        name="a.pdf", path="a.pdf", type="application/pdf", size=3, url="/x"
    )
    assert (_sent(picture)["width"], _sent(picture)["height"]) == (300, 100)
    assert "width" not in _sent(document) and "height" not in _sent(document)
