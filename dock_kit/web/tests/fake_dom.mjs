/**
 * Minimal dependency-free fake DOM for node --test unit tests of dock_kit/web.
 */

export class FakeElement {
  constructor(tagName) {
    this.tagName = String(tagName).toUpperCase();
    this._classSet = new Set();
    this.id = "";
    this.hidden = false;
    this.disabled = false;
    this.open = false;
    this.checked = false;
    this.value = "";
    this.type = "";
    this.name = "";
    this.min = "";
    this.max = "";
    this.step = "";
    this.pattern = "";
    this.placeholder = "";
    this.required = false;
    this.src = "";
    this.alt = "";
    this.title = "";
    this.htmlFor = "";
    this.children = [];
    this.attributes = new Map();
    this.dataset = {};
    this.style = {};
    this.listeners = new Map();
    this._textContent = "";
    const self = this;
    this.classList = {
      add(...names) {
        for (const n of names) {
          self._classSet.add(n);
        }
      },
      remove(...names) {
        for (const n of names) {
          self._classSet.delete(n);
        }
      },
      contains(name) {
        return self._classSet.has(name);
      },
      toggle(name, force) {
        const next = force === undefined ? !self._classSet.has(name) : Boolean(force);
        if (next) {
          self._classSet.add(name);
        } else {
          self._classSet.delete(name);
        }
        return next;
      },
    };
  }

  get className() {
    return Array.from(this._classSet).join(" ");
  }

  set className(val) {
    this._classSet = new Set(String(val || "").split(/\s+/).filter(Boolean));
  }

  get textContent() {
    if (this.children.length === 0) {
      return this._textContent;
    }
    return this._textContent + this.children.map((c) => c.textContent).join("");
  }

  set textContent(val) {
    this._textContent = val == null ? "" : String(val);
    this.children = [];
  }

  appendChild(child) {
    this.children.push(child);
    return child;
  }

  append(...nodes) {
    for (const node of nodes) {
      this.appendChild(node);
    }
  }

  replaceChildren(...nodes) {
    this.children = [];
    this._textContent = "";
    for (const node of nodes) {
      this.appendChild(node);
    }
  }

  setAttribute(name, val) {
    this.attributes.set(name, String(val));
    if (name === "id") {
      this.id = String(val);
    }
  }

  getAttribute(name) {
    return this.attributes.has(name) ? this.attributes.get(name) : null;
  }

  addEventListener(type, fn) {
    if (!this.listeners.has(type)) {
      this.listeners.set(type, []);
    }
    this.listeners.get(type).push(fn);
  }

  dispatchEvent(event) {
    const evt = {
      preventDefault() {},
      stopPropagation() {},
      ...event,
      target: event.target ?? this,
      currentTarget: this,
    };
    const handlers = this.listeners.get(evt.type) ?? [];
    for (const fn of handlers) {
      fn(evt);
    }
    return true;
  }

  click() {
    this.dispatchEvent({ type: "click" });
  }

  querySelectorAll(selector) {
    const parts = selector.trim().split(/\s+/);
    if (parts.length > 1) {
      let current = [this];
      for (const part of parts) {
        const next = [];
        for (const node of current) {
          next.push(...node.querySelectorAll(part));
        }
        current = next;
      }
      return current;
    }
    const results = [];
    const match = (el) => {
      if (selector.startsWith(".")) {
        const cls = selector.slice(1);
        return (
          el.classList.contains(cls) ||
          el.className.split(/\s+/).includes(cls)
        );
      }
      if (selector.startsWith("#")) {
        return el.id === selector.slice(1);
      }
      if (selector.startsWith("[") && selector.endsWith("]")) {
        const inner = selector.slice(1, -1);
        const eq = inner.indexOf("=");
        if (eq === -1) {
          return el.attributes.has(inner);
        }
        const key = inner.slice(0, eq);
        const expected = inner.slice(eq + 1).replace(/^"|"$/g, "");
        return el.getAttribute(key) === expected;
      }
      return el.tagName === selector.toUpperCase();
    };
    const walk = (node) => {
      for (const child of node.children) {
        if (match(child)) {
          results.push(child);
        }
        walk(child);
      }
    };
    walk(this);
    return results;
  }

  querySelector(selector) {
    return this.querySelectorAll(selector)[0] ?? null;
  }

  contains(target) {
    if (!target) {
      return false;
    }
    if (target === this) {
      return true;
    }
    for (const child of this.children) {
      if (child.contains(target)) {
        return true;
      }
    }
    return false;
  }

  showModal() {
    this.open = true;
  }

  close() {
    this.open = false;
  }
}

export function createFakeDocument() {
  const byId = new Map();
  const root = new FakeElement("body");
  return {
    title: "",
    body: root,
    activeElement: null,
    createElement(tag) {
      return new FakeElement(tag);
    },
    registerId(id, el) {
      el.id = id;
      byId.set(id, el);
      return el;
    },
    getElementById(id) {
      return byId.get(id) ?? root.querySelector(`#${id}`);
    },
  };
}
