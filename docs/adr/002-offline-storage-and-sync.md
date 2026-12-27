# ADR-002: Explicit Offline Downloads (`OPFS`/`IndexedDB`) and Progress Sync Queue

- **Status:** Accepted
- **Date:** 2026-12-27

## Context

A self-hosted personal library can easily exceed tens of gigabytes of PDFs and comics, far larger than mobile browser storage quotas. At the same time, users expect a PWA book reader to work reliably offline (flights, commutes, spotty reception) and sync reading progress and annotations seamlessly when reconnected.

## Decision

1. **Two-level offline book caching:**
   - **Auto-cache active book:** Opening a book caches its content (or current chapter/comic pages) locally so brief disconnects never interrupt reading.
   - **Explicit "Download for Offline":** Users explicitly choose which books/comics to pin offline in `OPFS` (with `IndexedDB` fallback) and can view/clear offline storage usage in Settings.
2. **Offline-first mutation queue:**
   - Reading progress, bookmarks, highlights, and reading sessions are written locally to `IndexedDB` immediately and queued for background sync.
   - On reconnect, progress resolves via last-write-wins (`updated_at`), while bookmarks and highlights use client-generated UUIDs for idempotent upsert/delete.

## Consequences

- **Positive:** Predictable mobile storage usage; instantaneous UI responsiveness even offline; zero lost highlights or page positions during travel.
- **Trade-offs:** Requires a clean local persistence layer in the frontend (`OPFS`/`IndexedDB` wrapper) and sync state indicators in the UI.
