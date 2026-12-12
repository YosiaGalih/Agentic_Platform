import { vi } from 'vitest';

/**
 * A scripted XMLHttpRequest for storage uploads. A test ends each transfer with `respond(status)`, or sets
 * `FakeXhr.autoStatus` so every sent request is answered on the next tick.
 */
export class FakeXhr {
  static last: FakeXhr | null = null;
  static all: FakeXhr[] = [];
  static autoStatus: number | null = null;
  method = '';
  url = '';
  headers: Record<string, string> = {};
  body: unknown = null;
  status = 0;
  aborted = false;
  upload: { onprogress: ((event: { lengthComputable: boolean; loaded: number }) => void) | null } = {
    onprogress: null,
  };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  ontimeout: (() => void) | null = null;
  onabort: (() => void) | null = null;

  constructor() {
    FakeXhr.last = this;
    FakeXhr.all.push(this);
  }

  open(method: string, url: string) {
    this.method = method;
    this.url = url;
  }

  setRequestHeader(name: string, value: string) {
    this.headers[name] = value;
  }

  send(body: unknown) {
    this.body = body;
    const status = FakeXhr.autoStatus;
    if (status !== null) {
      setTimeout(() => {
        const size = body instanceof Blob ? body.size : 0;
        this.upload.onprogress?.({ lengthComputable: true, loaded: size });
        this.respond(status);
      }, 0);
    }
  }

  abort() {
    this.aborted = true;
    this.onabort?.();
  }

  respond(status: number) {
    this.status = status;
    this.onload?.();
  }
}

/** Replaces the global XMLHttpRequest; undo with `vi.unstubAllGlobals()`. */
export function installFakeXhr(autoStatus: number | null = null) {
  FakeXhr.last = null;
  FakeXhr.all = [];
  FakeXhr.autoStatus = autoStatus;
  vi.stubGlobal('XMLHttpRequest', FakeXhr);
}

/** The requests that were opened (`open` called), in order. */
export function openedRequests(): FakeXhr[] {
  return FakeXhr.all.filter((xhr) => xhr.method !== '');
}
