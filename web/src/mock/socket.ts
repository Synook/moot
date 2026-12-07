// In-browser stand-in for WebSocket connected directly to a MockServer instance.

export interface MockSocketHost {
  readonly sockets: MockSocket[];
  accept(socket: MockSocket): void;
  command(socket: MockSocket, line: string): void;
  closed(socket: MockSocket, code: number, wasOpen: boolean): void;
}

/** In-browser WebSocket stand-in wired to a `MockSocketHost`. */
export class MockSocket {
  static readonly CONNECTING = 0;
  static readonly OPEN = 1;
  static readonly CLOSING = 2;
  static readonly CLOSED = 3;

  readyState = MockSocket.CONNECTING;
  onopen: ((event: Event) => void) | null = null;
  onmessage: ((event: MessageEvent) => void) | null = null;
  onclose: ((event: CloseEvent) => void) | null = null;
  readonly url: string;
  readonly sent: unknown[] = [];
  private readonly server: MockSocketHost;

  constructor(server: MockSocketHost, url: string) {
    this.server = server;
    this.url = url;
    server.sockets.push(this);
    setTimeout(() => server.accept(this), 0);
  }

  send(data: string): void {
    if (this.readyState !== MockSocket.OPEN) throw new Error("not open");
    const message = JSON.parse(data);
    this.sent.push(message);
    // Dispatch asynchronously so the console echoes the line first, matching real network timing.
    if (message.type === "command" && typeof message.line === "string") {
      queueMicrotask(() => this.server.command(this, message.line));
    }
  }

  /** Close code and reason passed by the client to `close()`, or `null` if not closed. */
  closedWith: { code: number | null; reason: string } | null = null;

  close(code?: number, reason?: string): void {
    this.closedWith = { code: code ?? null, reason: reason ?? "" };
    this.drop(code ?? 1005, reason ?? ""); // 1005: no status code present.
  }

  /** Deliver a server event to the client if the socket is open. */
  emit(event: object): void {
    if (this.readyState !== MockSocket.OPEN) return;
    this.onmessage?.({ data: JSON.stringify(event) } as MessageEvent);
  }

  /** Close the connection from either side with `code` and optional `reason`. */
  drop(code = 1000, reason = ""): void {
    if (this.readyState === MockSocket.CLOSED) return;
    const wasOpen = this.readyState === MockSocket.OPEN;
    this.readyState = MockSocket.CLOSED;
    this.onclose?.({ code, reason } as CloseEvent);
    this.server.closed(this, code, wasOpen);
  }

  open(): void {
    this.readyState = MockSocket.OPEN;
    this.onopen?.({} as Event);
  }

  /**
   * Drop the socket silently (as iOS does for backgrounded tabs) without firing `onclose`.
   * Notifies the server only when `heard` is true.
   */
  vanish(heard = false): void {
    if (this.readyState === MockSocket.CLOSED) return;
    const wasOpen = this.readyState === MockSocket.OPEN;
    this.readyState = MockSocket.CLOSED;
    if (heard) this.server.closed(this, 1006, wasOpen);
  }
}


export function socketClass(server: MockSocketHost): typeof WebSocket {
  class BoundSocket extends MockSocket {
    constructor(url: string | URL) {
      super(server, String(url));
    }
  }
  return BoundSocket as unknown as typeof WebSocket;
}
