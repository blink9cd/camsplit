/**
 * PageAppLive WKWebView message bridge client.
 *
 * Matches PageAppCore's live wire contract:
 * - Posts `{id, action, request}` to `window.webkit.messageHandlers.pageApp.postMessage`.
 * - Receives JSON strings (or objects in unit tests) via `window.pageApp.receive`:
 *   - `{id, ok: true, reply}` resolves the pending call with `reply`;
 *   - `{id, ok: false, error: {kind, detail}}` rejects with a `BridgeError`;
 *   - messages without `id` and with string `event` dispatch to `onEvent`.
 */

/** @type {readonly string[]} */
export const ERROR_KINDS = Object.freeze([
  "busy",
  "unknown-action",
  "bad-message",
  "timeout",
  "canceled",
  "backend",
  "native",
]);

/** Structured bridge failure matching PageAppCore's BridgeError kinds. */
export class BridgeError extends Error {
  /**
   * @param {string} kind
   * @param {string} detail
   */
  constructor(kind, detail) {
    super(`${kind}: ${detail}`);
    this.name = "BridgeError";
    this.kind = kind;
    this.detail = detail;
  }
}

/**
 * Parse a JSON string or validate a plain object; return null otherwise.
 * @param {unknown} raw
 * @returns {Record<string, any> | null}
 */
function readMessage(raw) {
  let value = raw;
  if (typeof raw === "string") {
    try {
      value = JSON.parse(raw);
    } catch {
      return null;
    }
  }
  const isObject =
    value !== null && typeof value === "object" && !Array.isArray(value);
  return isObject ? /** @type {Record<string, any>} */ (value) : null;
}

/**
 * Convert an `ok: false` error payload into a `BridgeError`.
 * @param {unknown} error
 * @returns {BridgeError}
 */
function errorFrom(error) {
  const known = readMessage(error);
  if (known === null || typeof known.kind !== "string") {
    return new BridgeError("bad-message", "the host sent an unreadable error");
  }
  const detail = String(known.detail ?? "");
  if (!ERROR_KINDS.includes(known.kind)) {
    return new BridgeError("bad-message", `unknown error kind ${known.kind}: ${detail}`);
  }
  return new BridgeError(known.kind, detail);
}

/**
 * Create a PageAppLive bridge over `post` and `onEvent`.
 * @param {(message: {id: string, action: string, request: Record<string, any>}) => void} post
 * @param {(event: Record<string, any>) => void} onEvent
 */
export function createBridge(post, onEvent) {
  /** @type {Map<string, {resolve: (reply: any) => void, reject: (err: Error) => void}>} */
  const pending = new Map();
  let counter = 0;

  /**
   * Post one action and return a promise for its reply.
   * @param {string} action
   * @param {Record<string, any>} [request]
   * @returns {Promise<any>}
   */
  function call(action, request = {}) {
    if (typeof action !== "string" || !action) {
      throw new TypeError("bridge call requires a non-empty action name");
    }
    counter += 1;
    const id = `r-${counter}`;
    return new Promise((resolve, reject) => {
      pending.set(id, { resolve, reject });
      try {
        post({ id, action, request });
      } catch (err) {
        pending.delete(id);
        const msg = err instanceof Error ? err.message : String(err);
        reject(new BridgeError("native", msg));
      }
    });
  }

  /**
   * Deliver one message from the Swift host; never throws.
   * @param {unknown} raw
   * @returns {boolean}
   */
  function receive(raw) {
    const message = readMessage(raw);
    if (message === null) {
      return false;
    }
    if (message.id === undefined) {
      if (typeof message.event !== "string") {
        return false;
      }
      if (typeof onEvent === "function") {
        onEvent(message);
      }
      return true;
    }
    const waiter = pending.get(message.id);
    if (waiter === undefined) {
      return false;
    }
    pending.delete(message.id);
    if (message.ok === true) {
      waiter.resolve(message.reply);
    } else {
      waiter.reject(errorFrom(message.error));
    }
    return true;
  }

  const pendingCount = () => pending.size;
  return { call, receive, pendingCount };
}
