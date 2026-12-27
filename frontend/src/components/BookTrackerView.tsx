import { useCallback, useEffect, useState, type FormEvent } from "react";
import { api } from "../api";
import type {
  BookNoteType,
  TrackedBook,
  TrackedBookFormat,
  TrackedBookPayload,
  TrackedBooksSummary,
  TrackedBookStatus,
} from "../types";

const STATUS_TABS: { value: TrackedBookStatus | "" | "lent"; label: string }[] = [
  { value: "", label: "All" },
  { value: "reading", label: "Reading" },
  { value: "to_read", label: "To Read" },
  { value: "finished", label: "Finished" },
  { value: "wishlist", label: "Wishlist" },
  { value: "paused", label: "Paused" },
  { value: "dnf", label: "DNF" },
  { value: "lent", label: "Lent Out" },
];

const STATUS_LABELS: Record<TrackedBookStatus, string> = {
  wishlist: "Wishlist",
  to_read: "To Read",
  reading: "Reading",
  finished: "Finished",
  paused: "Paused",
  dnf: "DNF",
};

const FORMAT_LABELS: Record<TrackedBookFormat, string> = {
  physical: "Physical",
  ebook: "Ebook",
  audiobook: "Audiobook",
};

interface BookFormState {
  title: string;
  author: string;
  isbn: string;
  format: TrackedBookFormat;
  language: string;
  status: TrackedBookStatus;
  total_pages: string;
  current_page: string;
  rating: string;
  started_on: string;
  finished_on: string;
  lent_to: string;
  lent_on: string;
  shelf_location: string;
  tags: string;
  review: string;
}

const EMPTY_FORM: BookFormState = {
  title: "",
  author: "",
  isbn: "",
  format: "physical",
  language: "English",
  status: "to_read",
  total_pages: "",
  current_page: "0",
  rating: "",
  started_on: "",
  finished_on: "",
  lent_to: "",
  lent_on: "",
  shelf_location: "",
  tags: "",
  review: "",
};

function bookToForm(book: TrackedBook): BookFormState {
  return {
    title: book.title,
    author: book.author,
    isbn: book.isbn,
    format: book.format,
    language: book.language,
    status: book.status,
    total_pages: book.total_pages !== null ? String(book.total_pages) : "",
    current_page: String(book.current_page),
    rating: book.rating !== null ? String(book.rating) : "",
    started_on: book.started_on ?? "",
    finished_on: book.finished_on ?? "",
    lent_to: book.lent_to,
    lent_on: book.lent_on ?? "",
    shelf_location: book.shelf_location,
    tags: book.tags.join(", "),
    review: book.review,
  };
}

export function BookTrackerView() {
  const [books, setBooks] = useState<TrackedBook[]>([]);
  const [summary, setSummary] = useState<TrackedBooksSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const [statusTab, setStatusTab] = useState<TrackedBookStatus | "" | "lent">("");
  const [formatFilter, setFormatFilter] = useState<TrackedBookFormat | "">("");
  const [search, setSearch] = useState("");

  const [showForm, setShowForm] = useState(false);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [form, setForm] = useState<BookFormState>(EMPTY_FORM);
  const [saving, setSaving] = useState(false);

  const [expandedNotes, setExpandedNotes] = useState<Record<string, boolean>>({});
  const [noteDrafts, setNoteDrafts] = useState<
    Record<string, { note_type: BookNoteType; page_number: string; chapter: string; content: string }>
  >({});

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [items, sum] = await Promise.all([
        api.listTrackedBooks({
          status: statusTab && statusTab !== "lent" ? statusTab : undefined,
          lent_only: statusTab === "lent",
          format: formatFilter || undefined,
          q: search.trim() || undefined,
        }),
        api.getTrackerSummary(),
      ]);
      setBooks(items);
      setSummary(sum);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to load book tracker");
    } finally {
      setLoading(false);
    }
  }, [formatFilter, search, statusTab]);

  useEffect(() => {
    const t = window.setTimeout(() => void loadAll(), 120);
    return () => window.clearTimeout(t);
  }, [loadAll]);

  function openNewForm() {
    setEditingId(null);
    setForm(EMPTY_FORM);
    setShowForm(true);
  }

  function openEditForm(book: TrackedBook) {
    setEditingId(book.id);
    setForm(bookToForm(book));
    setShowForm(true);
  }

  async function handleSaveBook(e: FormEvent) {
    e.preventDefault();
    if (!form.title.trim()) return;
    setSaving(true);
    setError(null);
    try {
      const payload: TrackedBookPayload = {
        title: form.title.trim(),
        author: form.author.trim(),
        isbn: form.isbn.trim(),
        format: form.format,
        language: form.language.trim() || "English",
        status: form.status,
        total_pages: form.total_pages.trim() ? Number.parseInt(form.total_pages, 10) : null,
        current_page: form.current_page.trim() ? Number.parseInt(form.current_page, 10) || 0 : 0,
        rating: form.rating.trim() ? Number.parseInt(form.rating, 10) : null,
        started_on: form.started_on.trim() || null,
        finished_on: form.finished_on.trim() || null,
        lent_to: form.lent_to.trim(),
        lent_on: form.lent_on.trim() || null,
        shelf_location: form.shelf_location.trim(),
        tags: form.tags
          .split(",")
          .map((t) => t.trim())
          .filter(Boolean),
        review: form.review.trim(),
      };
      if (editingId) {
        await api.updateTrackedBook(editingId, payload);
      } else {
        await api.createTrackedBook(payload);
      }
      setShowForm(false);
      setEditingId(null);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save book");
    } finally {
      setSaving(false);
    }
  }

  async function handleBumpPages(book: TrackedBook, delta: number) {
    const nextPage = Math.max(
      0,
      book.total_pages ? Math.min(book.total_pages, book.current_page + delta) : book.current_page + delta,
    );
    const nextStatus =
      book.total_pages && nextPage >= book.total_pages
        ? "finished"
        : book.status === "to_read"
          ? "reading"
          : book.status;
    try {
      await api.updateTrackedBook(book.id, { current_page: nextPage, status: nextStatus });
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update page progress");
    }
  }

  async function handleMarkReturned(book: TrackedBook) {
    try {
      await api.updateTrackedBook(book.id, { lent_to: "", lent_on: null });
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to mark returned");
    }
  }

  async function handleDeleteBook(book: TrackedBook) {
    if (!window.confirm(`Delete "${book.title}" and all its saved quotes/notes?`)) return;
    try {
      await api.deleteTrackedBook(book.id);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete book");
    }
  }

  async function handleAddNote(bookId: string) {
    const draft = noteDrafts[bookId] ?? {
      note_type: "quote" as BookNoteType,
      page_number: "",
      chapter: "",
      content: "",
    };
    if (!draft.content.trim()) return;
    try {
      await api.addBookNote(bookId, {
        note_type: draft.note_type,
        page_number: draft.page_number.trim() ? Number.parseInt(draft.page_number, 10) : null,
        chapter: draft.chapter.trim(),
        content: draft.content.trim(),
      });
      setNoteDrafts((prev) => ({
        ...prev,
        [bookId]: { note_type: draft.note_type, page_number: "", chapter: "", content: "" },
      }));
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save note");
    }
  }

  async function handleDeleteNote(bookId: string, noteId: string) {
    try {
      await api.deleteBookNote(bookId, noteId);
      await loadAll();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to delete note");
    }
  }

  return (
    <main className="main-container">
      {error && <div className="banner error">{error}</div>}

      {summary && (
        <div className="tracker-stats-grid">
          <div className="tracker-stat-card">
            <div className="tracker-stat-value">{summary.total}</div>
            <div className="tracker-stat-label">Tracked Books</div>
          </div>
          <div className="tracker-stat-card">
            <div className="tracker-stat-value">{summary.reading_now}</div>
            <div className="tracker-stat-label">Reading Now</div>
          </div>
          <div className="tracker-stat-card">
            <div className="tracker-stat-value">{summary.finished_this_year}</div>
            <div className="tracker-stat-label">Finished This Year</div>
          </div>
          <div className="tracker-stat-card">
            <div className="tracker-stat-value">{summary.pages_read.toLocaleString()}</div>
            <div className="tracker-stat-label">Pages Read</div>
          </div>
          <div className="tracker-stat-card">
            <div className="tracker-stat-value">{summary.lent_out}</div>
            <div className="tracker-stat-label">Lent Out</div>
          </div>
        </div>
      )}

      <div className="toolbar">
        <input
          type="search"
          className="search-input"
          placeholder="Search title, author, ISBN, shelf, tag..."
          value={search}
          onChange={(e) => setSearch(e.target.value)}
        />

        <select
          className="btn"
          value={formatFilter}
          onChange={(e) => setFormatFilter(e.target.value as TrackedBookFormat | "")}
          aria-label="Filter by book format"
        >
          <option value="">All formats</option>
          <option value="physical">Physical</option>
          <option value="ebook">Ebook</option>
          <option value="audiobook">Audiobook</option>
        </select>

        <button type="button" className="btn btn-primary" onClick={openNewForm}>
          + Add Book
        </button>
      </div>

      <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap", marginBottom: "1rem" }}>
        {STATUS_TABS.map((tab) => (
          <button
            key={tab.value || "all"}
            type="button"
            className={`btn ${statusTab === tab.value ? "btn-active" : ""}`}
            onClick={() => setStatusTab(tab.value)}
          >
            {tab.label}
          </button>
        ))}
      </div>

      {showForm && (
        <form className="settings-card tracker-form" onSubmit={(e) => void handleSaveBook(e)}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", marginBottom: "0.9rem" }}>
            <h2 style={{ margin: 0 }}>{editingId ? "Edit Book" : "Add Book to Tracker"}</h2>
            <button type="button" className="btn" onClick={() => setShowForm(false)}>
              ✕
            </button>
          </div>

          <div className="tracker-form-grid">
            <label>
              Title *
              <input
                required
                className="tracker-input"
                value={form.title}
                onChange={(e) => setForm({ ...form, title: e.target.value })}
              />
            </label>
            <label>
              Author
              <input
                className="tracker-input"
                value={form.author}
                onChange={(e) => setForm({ ...form, author: e.target.value })}
              />
            </label>
            <label>
              Format
              <select
                className="tracker-input"
                value={form.format}
                onChange={(e) => setForm({ ...form, format: e.target.value as TrackedBookFormat })}
              >
                <option value="physical">Physical</option>
                <option value="ebook">Ebook</option>
                <option value="audiobook">Audiobook</option>
              </select>
            </label>
            <label>
              Status
              <select
                className="tracker-input"
                value={form.status}
                onChange={(e) => setForm({ ...form, status: e.target.value as TrackedBookStatus })}
              >
                {Object.entries(STATUS_LABELS).map(([k, label]) => (
                  <option key={k} value={k}>
                    {label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Language
              <input
                className="tracker-input"
                value={form.language}
                onChange={(e) => setForm({ ...form, language: e.target.value })}
              />
            </label>
            <label>
              ISBN
              <input
                className="tracker-input"
                value={form.isbn}
                onChange={(e) => setForm({ ...form, isbn: e.target.value })}
              />
            </label>
            <label>
              Current Page
              <input
                type="number"
                min={0}
                className="tracker-input"
                value={form.current_page}
                onChange={(e) => setForm({ ...form, current_page: e.target.value })}
              />
            </label>
            <label>
              Total Pages
              <input
                type="number"
                min={1}
                className="tracker-input"
                value={form.total_pages}
                onChange={(e) => setForm({ ...form, total_pages: e.target.value })}
              />
            </label>
            <label>
              Rating (1–5)
              <select
                className="tracker-input"
                value={form.rating}
                onChange={(e) => setForm({ ...form, rating: e.target.value })}
              >
                <option value="">Unrated</option>
                <option value="5">★★★★★ (5)</option>
                <option value="4">★★★★ (4)</option>
                <option value="3">★★★ (3)</option>
                <option value="2">★★ (2)</option>
                <option value="1">★ (1)</option>
              </select>
            </label>
            <label>
              Shelf / Location
              <input
                className="tracker-input"
                placeholder="e.g. Living room shelf 2"
                value={form.shelf_location}
                onChange={(e) => setForm({ ...form, shelf_location: e.target.value })}
              />
            </label>
            <label>
              Started On
              <input
                type="date"
                className="tracker-input"
                value={form.started_on}
                onChange={(e) => setForm({ ...form, started_on: e.target.value })}
              />
            </label>
            <label>
              Finished On
              <input
                type="date"
                className="tracker-input"
                value={form.finished_on}
                onChange={(e) => setForm({ ...form, finished_on: e.target.value })}
              />
            </label>
            <label>
              Lent To
              <input
                className="tracker-input"
                placeholder="Borrower name"
                value={form.lent_to}
                onChange={(e) => setForm({ ...form, lent_to: e.target.value })}
              />
            </label>
            <label>
              Lent On
              <input
                type="date"
                className="tracker-input"
                value={form.lent_on}
                onChange={(e) => setForm({ ...form, lent_on: e.target.value })}
              />
            </label>
            <label style={{ gridColumn: "1 / -1" }}>
              Tags (comma-separated)
              <input
                className="tracker-input"
                placeholder="kannada, fiction, classic"
                value={form.tags}
                onChange={(e) => setForm({ ...form, tags: e.target.value })}
              />
            </label>
            <label style={{ gridColumn: "1 / -1" }}>
              Review / Summary
              <textarea
                rows={3}
                className="tracker-input"
                value={form.review}
                onChange={(e) => setForm({ ...form, review: e.target.value })}
              />
            </label>
          </div>

          <div style={{ display: "flex", gap: "0.5rem", marginTop: "0.9rem" }}>
            <button type="submit" className="btn btn-primary" disabled={saving}>
              {saving ? "Saving…" : editingId ? "Save Changes" : "Add Book"}
            </button>
            <button type="button" className="btn" onClick={() => setShowForm(false)}>
              Cancel
            </button>
          </div>
        </form>
      )}

      {loading ? (
        <div className="empty-state">Loading tracked books...</div>
      ) : books.length === 0 ? (
        <div className="empty-state">
          <p style={{ fontSize: "1.05rem", marginBottom: "0.4rem" }}>No tracked books match this filter.</p>
          <p style={{ fontSize: "0.9rem", margin: 0 }}>
            Click <strong>+ Add Book</strong> to track physical books, audiobooks, wishlists, lending, and reading notes.
          </p>
        </div>
      ) : (
        <div className="tracker-book-list">
          {books.map((book) => {
            const notesOpen = Boolean(expandedNotes[book.id]);
            const draft = noteDrafts[book.id] ?? {
              note_type: "quote" as BookNoteType,
              page_number: "",
              chapter: "",
              content: "",
            };
            return (
              <article key={book.id} className="tracker-book-card">
                <div className="tracker-book-top">
                  <div>
                    <h2 className="book-title" style={{ margin: 0 }}>{book.title}</h2>
                    <div className="book-author" style={{ marginTop: "0.2rem" }}>
                      {[book.author, book.language, FORMAT_LABELS[book.format]]
                        .filter(Boolean)
                        .join(" · ")}
                      {book.rating ? ` · ${"★".repeat(book.rating)}` : ""}
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap", alignItems: "center" }}>
                    <span className="badge">{STATUS_LABELS[book.status]}</span>
                    {book.lent_to && (
                      <span className="badge" style={{ borderColor: "var(--accent)", color: "var(--accent)" }}>
                        Lent to {book.lent_to}
                      </span>
                    )}
                  </div>
                </div>

                <div className="tracker-progress-row">
                  <span style={{ fontSize: "0.84rem", color: "var(--text-muted)" }}>
                    Page {book.current_page}
                    {book.total_pages ? ` / ${book.total_pages} (${book.progress_percent}%)` : ""}
                    {book.shelf_location ? ` · Shelf: ${book.shelf_location}` : ""}
                    {book.started_on ? ` · Started ${book.started_on}` : ""}
                    {book.finished_on ? ` · Finished ${book.finished_on}` : ""}
                  </span>
                  <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap" }}>
                    <button
                      type="button"
                      className="btn"
                      style={{ padding: "0.2rem 0.5rem", fontSize: "0.78rem" }}
                      onClick={() => void handleBumpPages(book, 10)}
                    >
                      +10p
                    </button>
                    {book.lent_to && (
                      <button
                        type="button"
                        className="btn"
                        style={{ padding: "0.2rem 0.5rem", fontSize: "0.78rem" }}
                        onClick={() => void handleMarkReturned(book)}
                      >
                        Mark Returned
                      </button>
                    )}
                  </div>
                </div>

                {book.total_pages && (
                  <div className="progress-track" style={{ margin: "0.4rem 0 0.5rem" }}>
                    <div className="progress-fill" style={{ width: `${book.progress_percent}%` }} />
                  </div>
                )}

                {book.tags.length > 0 && (
                  <div style={{ display: "flex", gap: "0.3rem", flexWrap: "wrap", marginTop: "0.4rem" }}>
                    {book.tags.map((t) => (
                      <span key={t} className="badge" style={{ fontSize: "0.72rem" }}>
                        #{t}
                      </span>
                    ))}
                  </div>
                )}

                {book.review && (
                  <p style={{ margin: "0.55rem 0 0", fontSize: "0.88rem", color: "var(--text-muted)" }}>
                    {book.review}
                  </p>
                )}

                <div className="tracker-card-actions">
                  <button
                    type="button"
                    className="btn"
                    style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
                    onClick={() =>
                      setExpandedNotes((prev) => ({ ...prev, [book.id]: !notesOpen }))
                    }
                  >
                    {notesOpen
                      ? "Hide Notes"
                      : `Quotes & Notes (${book.notes.length})`}
                  </button>
                  <button
                    type="button"
                    className="btn"
                    style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
                    onClick={() => openEditForm(book)}
                  >
                    Edit
                  </button>
                  <button
                    type="button"
                    className="btn btn-danger"
                    style={{ padding: "0.22rem 0.55rem", fontSize: "0.78rem" }}
                    onClick={() => void handleDeleteBook(book)}
                  >
                    Delete
                  </button>
                </div>

                {notesOpen && (
                  <div className="tracker-notes-panel">
                    <div className="tracker-note-form">
                      <select
                        className="tracker-input"
                        style={{ width: "auto" }}
                        value={draft.note_type}
                        onChange={(e) =>
                          setNoteDrafts((prev) => ({
                            ...prev,
                            [book.id]: { ...draft, note_type: e.target.value as BookNoteType },
                          }))
                        }
                      >
                        <option value="quote">Quote</option>
                        <option value="note">Note</option>
                        <option value="summary">Summary</option>
                      </select>
                      <input
                        type="number"
                        min={0}
                        placeholder="Page"
                        className="tracker-input"
                        style={{ width: "84px" }}
                        value={draft.page_number}
                        onChange={(e) =>
                          setNoteDrafts((prev) => ({
                            ...prev,
                            [book.id]: { ...draft, page_number: e.target.value },
                          }))
                        }
                      />
                      <input
                        placeholder="Chapter (optional)"
                        className="tracker-input"
                        style={{ flex: 1, minWidth: "130px" }}
                        value={draft.chapter}
                        onChange={(e) =>
                          setNoteDrafts((prev) => ({
                            ...prev,
                            [book.id]: { ...draft, chapter: e.target.value },
                          }))
                        }
                      />
                    </div>
                    <div style={{ display: "flex", gap: "0.45rem", marginTop: "0.45rem" }}>
                      <textarea
                        rows={2}
                        className="tracker-input"
                        style={{ flex: 1 }}
                        placeholder="Add a favorite quote, note, or chapter summary..."
                        value={draft.content}
                        onChange={(e) =>
                          setNoteDrafts((prev) => ({
                            ...prev,
                            [book.id]: { ...draft, content: e.target.value },
                          }))
                        }
                      />
                      <button
                        type="button"
                        className="btn btn-primary"
                        onClick={() => void handleAddNote(book.id)}
                      >
                        Save
                      </button>
                    </div>

                    {book.notes.length > 0 && (
                      <div className="tracker-notes-list">
                        {book.notes.map((n) => (
                          <div key={n.id} className="tracker-note-item">
                            <div style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem" }}>
                              <span style={{ fontSize: "0.76rem", color: "var(--text-muted)" }}>
                                <strong>{n.note_type.toUpperCase()}</strong>
                                {n.page_number !== null ? ` · p.${n.page_number}` : ""}
                                {n.chapter ? ` · ${n.chapter}` : ""}
                              </span>
                              <button
                                type="button"
                                className="btn btn-danger"
                                style={{ padding: "0.1rem 0.4rem", fontSize: "0.72rem" }}
                                onClick={() => void handleDeleteNote(book.id, n.id)}
                              >
                                ✕
                              </button>
                            </div>
                            <p style={{ margin: "0.3rem 0 0", fontSize: "0.86rem", whiteSpace: "pre-wrap" }}>
                              {n.content}
                            </p>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}
              </article>
            );
          })}
        </div>
      )}
    </main>
  );
}
