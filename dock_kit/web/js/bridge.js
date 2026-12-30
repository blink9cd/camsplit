/**
 * Host bridge adapter for the generic Dock Kit PageApp web UI.
 *
 * Wraps the TrayKit.Shell WebView2 message protocol (`window.webkit.messageHandlers.pageApp`
 * and `window.pageApp.receive`) for all 10 Python bridge actions, 5 native host actions,
 * OS drag-and-drop (`window.pageApp.postDroppedFiles`), and host-to-web events.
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

const DEFAULT_CALL_TIMEOUT_MS = 60_000;

/** Structured bridge failure matching TrayKit.Core.PageAppReplyShaper error kinds. */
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
 * Convert a host `ok: false` error payload into a `BridgeError`.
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
    return new BridgeError(
      "bad-message",
      `unknown error kind ${known.kind}: ${detail}`,
    );
  }
  return new BridgeError(known.kind, detail);
}

/**
 * Unwrap a schema-1 Python bridge reply, throwing `BridgeError("backend", ...)` when `ok === false`.
 * @param {any} reply
 * @returns {any}
 */
function unwrapBackendReply(reply) {
  if (reply && typeof reply === "object" && reply.ok === false) {
    throw new BridgeError("backend", String(reply.error || "action failed"));
  }
  return reply;
}

/**
 * Create a low-level request/reply and event multiplexer over `post` and `onEvent`.
 * @param {(message: {id: string, action: string, request: Record<string, any>}) => void} post
 * @param {(event: Record<string, any>) => void} onEvent
 * @param {{ timeoutMs?: number }} [options]
 */
export function createBridge(
  post,
  onEvent,
  { timeoutMs = DEFAULT_CALL_TIMEOUT_MS } = {},
) {
  /** @type {Map<string, {resolve: (reply: any) => void, reject: (err: Error) => void, timer: ReturnType<typeof setTimeout> | null}>} */
  const pending = new Map();
  let counter = 0;

  /**
   * Post one action and return a promise for its host reply.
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
      /** @type {ReturnType<typeof setTimeout> | null} */
      let timer = null;
      if (timeoutMs > 0) {
        timer = setTimeout(() => {
          pending.delete(id);
          reject(
            new BridgeError(
              "timeout",
              `host did not reply to ${action} within ${timeoutMs}ms`,
            ),
          );
        }, timeoutMs);
        const nodeTimer = /** @type {any} */ (timer);
        if (typeof nodeTimer.unref === "function") {
          nodeTimer.unref();
        }
      }
      pending.set(id, { resolve, reject, timer });
      try {
        post({ id, action, request });
      } catch (err) {
        if (timer !== null) {
          clearTimeout(timer);
        }
        pending.delete(id);
        reject(new BridgeError("native", /** @type {Error} */ (err).message));
      }
    });
  }

  /**
   * Deliver one reply or host event from the native shell; never throws.
   * @param {unknown} raw
   * @returns {boolean}
   */
  function receive(raw) {
    const message = readMessage(raw);
    if (message === null) {
      return false;
    }
    if (message.id === undefined) {
      if (typeof message.event !== "string" || !message.event) {
        return false;
      }
      onEvent(message);
      return true;
    }
    const waiter = pending.get(message.id);
    if (waiter === undefined) {
      return false;
    }
    pending.delete(message.id);
    if (waiter.timer !== null) {
      clearTimeout(waiter.timer);
    }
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

/**
 * Create the high-level Dock Kit bridge attached to `win`.
 * Preserves any existing `win.pageApp.postDroppedFiles` shim injected by TrayKit.Shell.
 * @param {any} win
 */
export function createDockBridge(win) {
  /** @type {Set<(event: Record<string, any>) => void>} */
  const listeners = new Set();

  const post = (message) => {
    const handler = win?.webkit?.messageHandlers?.pageApp;
    if (!handler || typeof handler.postMessage !== "function") {
      throw new Error("native pageApp host is not connected");
    }
    handler.postMessage(message);
  };

  const low = createBridge(post, (event) => {
    for (const fn of listeners) {
      fn(event);
    }
  });

  win.pageApp = Object.assign(win.pageApp || {}, { receive: low.receive });
  win.__pageAppReceive = low.receive;

  return {
    /**
     * Subscribe to host events (`file-dropped`, `drop-rejected`, `focus-job`, `menu`).
     * @param {(event: Record<string, any>) => void} handler
     * @returns {() => void}
     */
    onEvent(handler) {
      listeners.add(handler);
      return () => {
        listeners.delete(handler);
      };
    },

    /** Forward a DOM FileList from a drop event to TrayKit.Shell. */
    /** @param {any} fileList */
    postDroppedFiles(fileList) {
      const sender = win?.pageApp?.postDroppedFiles;
      if (typeof sender !== "function") {
        return false;
      }
      sender(fileList);
      return true;
    },

    async getManifestUi() {
      return unwrapBackendReply(await low.call("get-manifest-ui", {}));
    },

    /** @param {{ rows?: number, selected_job_id?: string | null }} [opts] */
    async getStatus(opts = {}) {
      /** @type {Record<string, any>} */
      const req = {};
      if (typeof opts.rows === "number") {
        req.rows = opts.rows;
      }
      if (typeof opts.selected_job_id === "string" && opts.selected_job_id) {
        req.selected_job_id = opts.selected_job_id;
      }
      return unwrapBackendReply(await low.call("get-status", req));
    },

    /**
     * @param {string[]} paths
     * @param {{ action?: string, extra_file?: string | null }} [opts]
     */
    async enqueue(paths, opts = {}) {
      /** @type {Record<string, any>} */
      const req = { paths };
      if (opts.action) {
        req.action = opts.action;
      }
      if (opts.extra_file) {
        req.extra_file = opts.extra_file;
      }
      return unwrapBackendReply(await low.call("enqueue", req));
    },

    /** @param {string} action */
    async runGlobal(action) {
      return unwrapBackendReply(await low.call("run-global", { action }));
    },

    /** @param {string | null} [jobId] */
    async stop(jobId = null) {
      const req = jobId ? { job_id: jobId } : {};
      return unwrapBackendReply(await low.call("stop", req));
    },

    /** @param {string} jobId */
    async remove(jobId) {
      return unwrapBackendReply(await low.call("remove", { job_id: jobId }));
    },

    /** @param {{ job_id?: string, job_ids?: string[], all?: boolean }} opts */
    async forget(opts) {
      return unwrapBackendReply(await low.call("forget", opts));
    },

    /** @param {Record<string, any>} values */
    async saveSettings(values) {
      return unwrapBackendReply(await low.call("save-settings", { values }));
    },

    /** @param {Record<string, boolean>} values */
    async saveTomlSwitches(values) {
      return unwrapBackendReply(
        await low.call("save-toml-switches", { values }),
      );
    },

    /** @param {boolean} allowed */
    async setNotifications(allowed) {
      return unwrapBackendReply(
        await low.call("set-notifications", { allowed }),
      );
    },

    /**
     * Native file picker supporting optional `extensions`, `title`, `multiple`, and `initial_dir`.
     * @param {{ extensions?: string[], title?: string, multiple?: boolean, initial_dir?: string }} [opts]
     * @returns {Promise<string | string[] | null>}
     */
    async chooseFile(opts = {}) {
      /** @type {Record<string, any>} */
      const req = {};
      if (Array.isArray(opts.extensions) && opts.extensions.length > 0) {
        req.extensions = opts.extensions.map((ext) => ext.replace(/^\./, ""));
      }
      if (opts.title) {
        req.title = opts.title;
      }
      if (opts.multiple === true) {
        req.multiple = true;
      }
      if (opts.initial_dir) {
        req.initial_dir = opts.initial_dir;
      }
      const reply = await low.call("choose-file", req);
      if (opts.multiple === true) {
        return Array.isArray(reply?.paths) ? reply.paths : [];
      }
      return reply?.path ?? null;
    },

    /**
     * Native folder picker.
     * @param {{ title?: string }} [opts]
     * @returns {Promise<string | null>}
     */
    async chooseFolder(opts = {}) {
      const req = opts.title ? { title: opts.title } : {};
      const reply = await low.call("choose-folder", req);
      return reply?.path ?? null;
    },

    /** @param {string} path */
    async reveal(path) {
      return low.call("reveal", { path });
    },

    /** @param {string} id */
    async secretStatus(id) {
      return low.call("secret-status", { id });
    },

    /**
     * @param {string} id
     * @param {{ clear?: boolean }} [opts]
     */
    async openSecretSheet(id, opts = {}) {
      /** @type {Record<string, any>} */
      const req = { id };
      if (opts.clear === true) {
        req.clear = true;
      }
      return low.call("open-secret-sheet", req);
    },
  };
}
