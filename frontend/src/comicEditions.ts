import type { BookSummary } from "./types";

export interface ComicEditionGroup {
  key: string;
  book: BookSummary;
  editions: BookSummary[];
}

// Filename fallback titles replace hyphens with spaces, including inside the style tag.
const COLORIZED_TAG = /\s*\[Colorized(?:[\s-]+(?:Fast|Balanced|Rich|Style))?\](?:[\s-]+[0-9a-f]{6})?/gi;
const MODE_ORDER = ["fast", "balanced", "rich", "style"];

function editionIdentity(book: BookSummary): string {
  const title = book.title.replace(COLORIZED_TAG, "").trim().toLocaleLowerCase();
  const series = book.series_name.trim().toLocaleLowerCase();
  return JSON.stringify([series, book.series_index, title]);
}

/** Group editions of one comic volume while preserving their individual reading state. */
export function groupComicEditions(comics: BookSummary[]): ComicEditionGroup[] {
  const byId = new Map(comics.map((book) => [book.id, book]));
  const groups = new Map<string, BookSummary[]>();

  for (const book of comics) {
    const source = book.source_book_id ? byId.get(book.source_book_id) : undefined;
    const key = editionIdentity(source ?? book);
    const editions = groups.get(key) ?? [];
    editions.push(book);
    groups.set(key, editions);
  }

  return [...groups].map(([key, editions]) => {
    editions.sort((a, b) => {
      if (a.colorize_mode === null && b.colorize_mode !== null) return -1;
      if (a.colorize_mode !== null && b.colorize_mode === null) return 1;
      return MODE_ORDER.indexOf(a.colorize_mode ?? "") - MODE_ORDER.indexOf(b.colorize_mode ?? "");
    });
    return { key, book: editions[0], editions };
  });
}
