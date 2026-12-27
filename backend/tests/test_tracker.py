from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from backend.app.config import AppConfig, PathsConfig, ScannerConfig
from backend.app.main import create_app


def _make_client(tmp_path: Path) -> TestClient:
    cfg = AppConfig(
        paths=PathsConfig(
            library_dirs=[str(tmp_path / "lib")],
            upload_dir=str(tmp_path / "uploads"),
            data_dir=str(tmp_path / "data"),
        ),
        scanner=ScannerConfig(scan_on_startup=False),
        base_dir=tmp_path,
    )
    return TestClient(create_app(cfg))


def test_tracker_books_crud_lending_notes_and_summary(tmp_path: Path) -> None:
    client = _make_client(tmp_path)
    with client:
        create_res = client.post(
            "/api/tracker/books",
            json={
                "title": "Malegalli madumagalu",
                "author": "Kuvempu",
                "format": "physical",
                "language": "Kannada",
                "status": "reading",
                "total_pages": 600,
                "current_page": 400,
                "rating": 5,
                "lent_to": "Ravi",
                "shelf_location": "Shelf A",
                "tags": ["kannada", "classic", "Kannada"],
            },
        )
        assert create_res.status_code == 201
        book = create_res.json()
        assert book["title"] == "Malegalli madumagalu"
        assert book["progress_percent"] == 67
        assert book["started_on"] is not None
        assert book["lent_on"] is not None
        assert book["tags"] == ["kannada", "classic"]

        # Summary reflects 1 reading, 400 pages, 1 lent out
        summary = client.get("/api/tracker/books/summary").json()
        assert summary["total"] == 1
        assert summary["reading_now"] == 1
        assert summary["pages_read"] == 400
        assert summary["lent_out"] == 1

        # Filter by lent_only and search
        assert len(client.get("/api/tracker/books?lent_only=true").json()) == 1
        assert len(client.get("/api/tracker/books?q=Kuvempu").json()) == 1

        # Add a quote note
        note_res = client.post(
            f"/api/tracker/books/{book['id']}/notes",
            json={
                "note_type": "quote",
                "page_number": 401,
                "chapter": "Part 2",
                "content": "Nature in Malnad.",
            },
        )
        assert note_res.status_code == 201
        note = note_res.json()

        fetched = client.get(f"/api/tracker/books/{book['id']}").json()
        assert len(fetched["notes"]) == 1
        assert fetched["notes"][0]["content"] == "Nature in Malnad."

        # Mark returned & finished
        upd_res = client.put(
            f"/api/tracker/books/{book['id']}",
            json={"lent_to": "", "status": "finished"},
        )
        assert upd_res.status_code == 200
        updated = upd_res.json()
        assert updated["lent_to"] == ""
        assert updated["lent_on"] is None
        assert updated["current_page"] == 600
        assert updated["progress_percent"] == 100
        assert updated["finished_on"] is not None

        # Delete note and book
        assert client.delete(f"/api/tracker/books/{book['id']}/notes/{note['id']}").status_code == 204
        assert client.delete(f"/api/tracker/books/{book['id']}").status_code == 204
        assert client.get("/api/tracker/books").json() == []
