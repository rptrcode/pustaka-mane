declare module "foliate-js/view.js" {
  export interface FoliateTocItem {
    label: string;
    href: string;
    subitems?: FoliateTocItem[];
  }

  export interface FoliateRelocateDetail {
    fraction?: number;
    cfi?: string;
    tocItem?: { label?: string; href?: string };
    location?: { current?: number; total?: number };
  }

  export interface FoliateSearchMatch {
    cfi: string;
    excerpt?: { pre?: string; match?: string; post?: string };
  }

  export interface FoliateSearchEvent {
    label?: string;
    subitems?: FoliateSearchMatch[];
    cfi?: string;
    excerpt?: { pre?: string; match?: string; post?: string };
    progress?: number;
  }

  export interface FoliateRenderer extends HTMLElement {
    setStyles?: (css: string) => void;
    setAttribute(name: string, value: string): void;
  }

  export interface FoliateViewElement extends HTMLElement {
    book?: {
      toc?: FoliateTocItem[];
      metadata?: Record<string, unknown>;
    };
    renderer?: FoliateRenderer;
    open(file: File | string): Promise<void>;
    init(options?: { lastLocation?: string; showTextStart?: boolean }): Promise<void>;
    close(): void;
    goTo(target: string | number): Promise<void>;
    goToFraction(fraction: number): Promise<void>;
    prev(distance?: number): Promise<void>;
    next(distance?: number): Promise<void>;
    search(opts: { query: string }): AsyncGenerator<FoliateSearchEvent, void, unknown>;
    clearSearch(): void;
  }
}
