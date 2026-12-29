from __future__ import annotations

import io
import zipfile
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image

from backend.app.auth import hash_password
from backend.app.config import AppConfig, AuthConfig, PathsConfig, ScannerConfig, load_config
from backend.app.main import create_app


def _make_client(tmp_path: Path, auth_enabled: bool = False, password: str = "secret123") -> tuple[TestClient, Path]:
    lib_dir = tmp_path / "library"
    upload_dir = tmp_path / "uploads"
    data_dir = tmp_path / "data"
    lib_dir.mkdir(parents=True, exist_ok=True)
    upload_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    cfg = AppConfig(
        paths=PathsConfig(
            library_dirs=[str(lib_dir)],
            upload_dir=str(upload_dir),
            data_dir=str(data_dir),
        ),
        auth=AuthConfig(
            enabled=auth_enabled,
            password_hash=hash_password(password) if auth_enabled else "",
            session_secret="test-secret-key",
        ),
        scanner=ScannerConfig(scan_on_startup=True),
        base_dir=tmp_path,
    )
    app = create_app(cfg)
    return TestClient(app), lib_dir


def test_health_and_settings(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    with client:
        res = client.get("/api/health")
        assert res.status_code == 200
        body = res.json()
        assert body["status"] == "ok"
        assert body["app"] == "Pustaka Mane"
        assert body["capabilities"]["markdown"] is True
        assert body["capabilities"]["txt"] is True

        settings_res = client.get("/api/settings")
        assert settings_res.status_code == 200
        assert settings_res.json()["ui_language"] == "kn"
        assert settings_res.json()["theme"] == "sepia"
        assert settings_res.json()["theme_style"] == "aurora"

        updated = {
            "ui_language": "en",
            "theme": "oled",
            "theme_style": "midnight",
            "font_family": "sans",
            "font_size_px": 20,
            "line_height": 1.8,
            "max_width_px": 800,
            "reading_mode": "scrolled",
            "comic_layout": "double",
            "comic_direction": "rtl",
            "comic_fit": "fit-width",
            "library_view": "list",
            "completion_sound": "double",
        }
        put_res = client.put("/api/settings", json=updated)
        assert put_res.status_code == 200
        assert put_res.json() == updated

        assert client.get("/api/settings").json() == updated


def test_optional_auth_flow(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path, auth_enabled=True, password="my-passphrase")
    with client:
        status_res = client.get("/api/auth/status")
        assert status_res.status_code == 200
        assert status_res.json() == {"auth_enabled": True, "authenticated": False}

        assert client.get("/api/books").status_code == 401
        assert client.get("/api/settings").status_code == 401

        bad_login = client.post("/api/auth/login", json={"password": "wrong"})
        assert bad_login.status_code == 401

        good_login = client.post("/api/auth/login", json={"password": "my-passphrase"})
        assert good_login.status_code == 200
        assert good_login.json()["authenticated"] is True

        assert client.get("/api/books").status_code == 200
        assert client.get("/api/settings").status_code == 200

        logout = client.post("/api/auth/logout")
        assert logout.status_code == 200
        assert logout.json()["authenticated"] is False
        assert client.get("/api/books").status_code == 401


def test_markdown_scan_upload_read_and_progress(tmp_path: Path) -> None:
    client, lib_dir = _make_client(tmp_path)

    sample_fm = lib_dir / "notes.md"
    sample_fm.write_text(
        "---\n"
        "title: Designing Books\n"
        "author: Ada Lovelace\n"
        "description: Thoughts on typography and reading.\n"
        "---\n\n"
        "# Chapter 1\n\nHello world from Pustaka Mane!\n",
        encoding="utf-8",
    )

    sample_h1 = lib_dir / "guide.md"
    sample_h1.write_text("# Quick Start Guide\n\nSome introductory text here.\n", encoding="utf-8")

    with client:
        books = client.get("/api/books").json()
        assert len(books) == 2
        by_title = {b["title"]: b for b in books}
        assert "Designing Books" in by_title
        assert by_title["Designing Books"]["author"] == "Ada Lovelace"
        assert by_title["Designing Books"]["source_type"] == "scanned"
        assert "Quick Start Guide" in by_title

        book_id = by_title["Designing Books"]["id"]

        # Stream file
        file_res = client.get(f"/api/books/{book_id}/file")
        assert file_res.status_code == 200
        assert "# Chapter 1" in file_res.text

        # Update reading progress -> reading
        prog_res = client.put(
            f"/api/books/{book_id}/progress",
            json={"locator_type": "scroll", "locator_value": "0.42", "progress_percent": 42.0},
        )
        assert prog_res.status_code == 200
        assert prog_res.json()["status"] == "reading"
        assert prog_res.json()["progress_percent"] == 42.0

        # Update reading progress -> finished
        prog_done = client.put(
            f"/api/books/{book_id}/progress",
            json={"locator_type": "scroll", "locator_value": "0.99", "progress_percent": 99.0},
        )
        assert prog_done.status_code == 200
        assert prog_done.json()["status"] == "finished"

        # Upload a new markdown file
        up_res = client.post(
            "/api/books/upload",
            files={"file": ("uploaded_essay.md", b"# Uploaded Essay\n\nBody text.", "text/markdown")},
        )
        assert up_res.status_code == 201
        uploaded = up_res.json()
        assert uploaded["title"] == "Uploaded Essay"
        assert uploaded["source_type"] == "uploaded"

        # Upload a standalone mermaid file
        mmd_up = client.post(
            "/api/books/upload",
            files={"file": ("flow.mmd", b"flowchart LR\n  A[Start] --> B[Done]\n", "text/plain")},
        )
        assert mmd_up.status_code == 201
        mmd_doc = mmd_up.json()
        assert mmd_doc["format"] == "mermaid"
        assert mmd_doc["title"] == "flow"

        # Reject unsupported format cleanly
        bad_up = client.post(
            "/api/books/upload",
            files={"file": ("archive.exe", b"nope", "application/octet-stream")},
        )
        assert bad_up.status_code == 400

        # Deleting a scanned book must NOT delete the original file on disk
        del_scanned = client.delete(f"/api/books/{book_id}")
        assert del_scanned.status_code == 204
        assert sample_fm.is_file()

        # Deleting an uploaded book removes both DB row and uploaded file
        del_up = client.delete(f"/api/books/{uploaded['id']}")
        assert del_up.status_code == 204
        assert not (tmp_path / "uploads" / "uploaded_essay.md").exists()


def test_load_config_yaml_and_env_override(tmp_path: Path, monkeypatch) -> None:
    cfg_file = tmp_path / "config.yaml"
    cfg_file.write_text("server:\n  port: 9001\npaths:\n  data_dir: ./custom_data\n", encoding="utf-8")
    monkeypatch.setenv("PUSTAKA_PORT", "9123")
    cfg = load_config(cfg_file)
    assert cfg.server.port == 9123
    assert cfg.data_path == (tmp_path / "custom_data").resolve()


def _make_sample_epub(dest: Path) -> None:
    img_buf = io.BytesIO()
    Image.new("RGB", (600, 900), color=(44, 82, 130)).save(img_buf, format="PNG")

    container_xml = """<?xml version="1.0"?>
<container version="1.0" xmlns="urn:oasis:names:tc:opendocument:xmlns:container">
  <rootfiles>
    <rootfile full-path="OEBPS/content.opf" media-type="application/oebps-package+xml"/>
  </rootfiles>
</container>"""

    opf_xml = """<?xml version="1.0" encoding="utf-8"?>
<package xmlns="http://www.idpf.org/2007/opf" version="3.0">
  <metadata xmlns:dc="http://purl.org/dc/elements/1.1/">
    <dc:title>Malgudi Days</dc:title>
    <dc:creator>R. K. Narayan</dc:creator>
    <dc:description>Classic stories from Malgudi.</dc:description>
    <dc:language>en</dc:language>
    <meta name="cover" content="cover-img"/>
    <meta name="calibre:series" content="Malgudi"/>
    <meta name="calibre:series_index" content="1"/>
  </metadata>
  <manifest>
    <item id="cover-img" href="cover.png" media-type="image/png" properties="cover-image"/>
    <item id="ch1" href="ch1.xhtml" media-type="application/xhtml+xml"/>
  </manifest>
  <spine>
    <itemref idref="ch1"/>
  </spine>
</package>"""

    ch1_xhtml = """<?xml version="1.0" encoding="utf-8"?>
<html xmlns="http://www.w3.org/1999/xhtml"><head><title>Ch 1</title></head><body><h1>Chapter 1</h1><p>Welcome.</p></body></html>"""

    with zipfile.ZipFile(dest, "w") as zf:
        zf.writestr("mimetype", "application/epub+zip")
        zf.writestr("META-INF/container.xml", container_xml)
        zf.writestr("OEBPS/content.opf", opf_xml)
        zf.writestr("OEBPS/cover.png", img_buf.getvalue())
        zf.writestr("OEBPS/ch1.xhtml", ch1_xhtml)


def test_epub_and_fb2_metadata_covers_and_cfi_progress(tmp_path: Path) -> None:
    client, lib_dir = _make_client(tmp_path)
    epub_path = lib_dir / "malgudi.epub"
    _make_sample_epub(epub_path)

    with client:
        books = client.get("/api/books?format=epub").json()
        assert len(books) == 1
        book = books[0]
        assert book["title"] == "Malgudi Days"
        assert book["author"] == "R. K. Narayan"
        assert book["language"] == "en"
        assert book["series_name"] == "Malgudi"
        assert book["series_index"] == 1.0
        assert book["has_cover"] is True
        assert book["cover_url"] == f"/api/books/{book['id']}/cover"

        cover_res = client.get(book["cover_url"])
        assert cover_res.status_code == 200
        assert cover_res.headers["content-type"] == "image/webp"

        file_res = client.get(f"/api/books/{book['id']}/file")
        assert file_res.status_code == 200
        assert file_res.headers["content-type"] == "application/epub+zip"

        cfi = "epubcfi(/6/2!/4/2/1:0)"
        prog = client.put(
            f"/api/books/{book['id']}/progress",
            json={"locator_type": "cfi", "locator_value": cfi, "progress_percent": 33.5},
        )
        assert prog.status_code == 200
        assert prog.json()["locator_type"] == "cfi"
        assert prog.json()["locator_value"] == cfi

        fb2_xml = b"""<?xml version="1.0" encoding="utf-8"?>
<FictionBook xmlns="http://www.gribuser.ru/xml/fictionbook/2.0">
  <description><title-info>
    <author><first-name>Leo</first-name><last-name>Tolstoy</last-name></author>
    <book-title>Short Fable</book-title>
    <lang>en</lang>
  </title-info></description>
  <body><section><p>Once upon a time.</p></section></body>
</FictionBook>"""
        fb2_up = client.post(
            "/api/books/upload",
            files={"file": ("fable.fb2", fb2_xml, "application/x-fictionbook+xml")},
        )
        assert fb2_up.status_code == 201
        fb2_book = fb2_up.json()
        assert fb2_book["title"] == "Short Fable"
        assert fb2_book["author"] == "Leo Tolstoy"
        assert fb2_book["format"] == "fb2"


def _png_bytes(color: tuple[int, int, int]) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (300, 420), color=color).save(buf, format="PNG")
    return buf.getvalue()


def test_pdf_and_comic_streaming(tmp_path: Path) -> None:
    import py7zr
    import pymupdf

    client, lib_dir = _make_client(tmp_path)

    # Create a 2-page PDF with metadata
    pdf_path = lib_dir / "handbook.pdf"
    doc = pymupdf.open()
    doc.set_metadata({"title": "Field Handbook", "author": "Jane Doe", "subject": "PDF Guide"})
    p1 = doc.new_page()
    p1.insert_text((72, 72), "Page One")
    p2 = doc.new_page()
    p2.insert_text((72, 72), "Page Two")
    doc.save(pdf_path)
    doc.close()

    # Create a CBZ with ComicInfo.xml and unsorted page names to verify natural sorting
    cbz_path = lib_dir / "adventure_01.cbz"
    comic_xml = """<?xml version="1.0"?>
<ComicInfo>
  <Title>Into the Woods</Title>
  <Series>Forest Tales</Series>
  <Number>1</Number>
  <Writer>Sam Writer</Writer>
  <Summary>Issue one summary.</Summary>
</ComicInfo>"""
    with zipfile.ZipFile(cbz_path, "w") as zf:
        zf.writestr("ComicInfo.xml", comic_xml)
        zf.writestr("page10.png", _png_bytes((10, 20, 30)))
        zf.writestr("page2.png", _png_bytes((40, 50, 60)))
        zf.writestr("page1.png", _png_bytes((200, 100, 50)))

    # Create a CB7 comic archive
    cb7_src = tmp_path / "cb7_src"
    cb7_src.mkdir()
    (cb7_src / "01.png").write_bytes(_png_bytes((80, 120, 160)))
    (cb7_src / "02.png").write_bytes(_png_bytes((160, 120, 80)))
    cb7_path = lib_dir / "manga_vol1.cb7"
    with py7zr.SevenZipFile(cb7_path, "w") as sz:
        sz.write(cb7_src / "01.png", "01.png")
        sz.write(cb7_src / "02.png", "02.png")

    with client:
        # Verify PDF
        pdfs = client.get("/api/books?format=pdf").json()
        assert len(pdfs) == 1
        pdf_book = pdfs[0]
        assert pdf_book["title"] == "Field Handbook"
        assert pdf_book["author"] == "Jane Doe"
        assert pdf_book["page_count"] == 2
        assert pdf_book["has_cover"] is True
        assert client.get(pdf_book["cover_url"]).status_code == 200
        pdf_file = client.get(f"/api/books/{pdf_book['id']}/file")
        assert pdf_file.status_code == 200
        assert pdf_file.headers["content-type"] == "application/pdf"

        # Verify Comics filter returns both CBZ and CB7
        comics = client.get("/api/books?format=comic").json()
        assert len(comics) == 2
        by_fmt = {c["format"]: c for c in comics}

        cbz = by_fmt["cbz"]
        assert cbz["title"] == "Into the Woods"
        assert cbz["series_name"] == "Forest Tales"
        assert cbz["series_index"] == 1.0
        assert cbz["author"] == "Sam Writer"
        assert cbz["page_count"] == 3
        assert cbz["has_cover"] is True

        manifest = client.get(f"/api/books/{cbz['id']}/pages").json()
        assert manifest["page_count"] == 3
        assert [p["name"] for p in manifest["pages"]] == ["page1.png", "page2.png", "page10.png"]

        page0 = client.get(f"/api/books/{cbz['id']}/pages/0")
        assert page0.status_code == 200
        assert page0.headers["content-type"] == "image/png"
        assert client.get(f"/api/books/{cbz['id']}/pages/99").status_code == 404

        cb7 = by_fmt["cb7"]
        assert cb7["page_count"] == 2
        cb7_page = client.get(f"/api/books/{cb7['id']}/pages/1")
        assert cb7_page.status_code == 200
        assert cb7_page.headers["content-type"] == "image/png"


def test_serves_built_pwa_bundle(tmp_path: Path) -> None:
    client, _ = _make_client(tmp_path)
    with client:
        index_res = client.get("/")
        assert index_res.status_code == 200
        assert "ಪುಸ್ತಕ ಮನೆ" in index_res.text

        manifest_res = client.get("/manifest.webmanifest")
        assert manifest_res.status_code == 200
        assert "ಪುಸ್ತಕ ಮನೆ" in manifest_res.text

