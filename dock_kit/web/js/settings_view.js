/**
 * Settings drawer/panel renderer (`SettingsView`) for the generic Dock Kit Web UI.
 *
 * Renders:
 * - Grouped, collapsible `settings` controls (`switch`, `choice`, `number`, `text`,
 *   `file`, `folder`) with validation and Save
 * - `secrets` cards displaying configured status from native `secret-status` and
 *   Set / Update… / Clear buttons invoking native `open-secret-sheet` (zero plaintext secrets)
 * - `toml_switches` checkboxes with Save
 * - Desktop Notifications toggle
 */

import { groupSettingsSpecs, validateSettingValue } from "./state.js";

/**
 * Create an element with optional className and textContent.
 * @param {any} doc
 * @param {string} tag
 * @param {string} [className]
 * @param {string} [text]
 * @returns {any}
 */
function el(doc, tag, className = "", text = "") {
  const node = doc.createElement(tag);
  if (className) {
    node.className = className;
  }
  if (text) {
    node.textContent = text;
  }
  return node;
}

/**
 * Build one setting field row and register a reader callback into `readers`.
 * @param {any} doc
 * @param {Record<string, any>} spec
 * @param {any} currentValue
 * @param {Map<string, () => any>} readers
 * @param {Record<string, any>} handlers
 * @returns {any}
 */
function buildSettingField(doc, spec, currentValue, readers, handlers) {
  const row = el(doc, "div", "setting-row");
  const inputId = `setting-${spec.key}`;

  if (spec.kind === "switch") {
    const label = el(doc, "label", "checkbox-label");
    const input = el(doc, "input", "setting-checkbox");
    input.type = "checkbox";
    input.id = inputId;
    input.checked = currentValue === true;
    readers.set(spec.key, () => (input.checked ? true : null));
    label.append(input, el(doc, "span", "", String(spec.label)));
    row.appendChild(label);
    return row;
  }

  const label = el(doc, "label", "field-label", String(spec.label));
  label.htmlFor = inputId;
  row.appendChild(label);

  if (spec.kind === "choice") {
    const select = el(doc, "select", "field-input");
    select.id = inputId;
    const blank = el(
      doc,
      "option",
      "",
      spec.default_hint ? `Default (${spec.default_hint})` : "Default",
    );
    blank.value = "";
    select.appendChild(blank);
    const choices = Array.isArray(spec.choices) ? spec.choices : [];
    for (const ch of choices) {
      const opt = el(doc, "option", "", String(ch));
      opt.value = String(ch);
      select.appendChild(opt);
    }
    select.value = currentValue == null ? "" : String(currentValue);
    readers.set(spec.key, () => (select.value ? select.value : null));
    row.appendChild(select);
    return row;
  }

  const inputWrap = el(doc, "div", "field-control-wrap");
  const input = el(doc, "input", "field-input");
  input.id = inputId;
  input.type = spec.kind === "number" ? "number" : "text";
  if (spec.default_hint) {
    input.placeholder = String(spec.default_hint);
  }
  if (spec.kind === "number") {
    if (spec.min !== undefined) {
      input.min = String(spec.min);
    }
    if (spec.max !== undefined) {
      input.max = String(spec.max);
    }
    input.step = spec.integer ? "1" : "any";
  }
  if (spec.kind === "text" && spec.pattern) {
    input.pattern = String(spec.pattern);
  }
  input.value = currentValue == null ? "" : String(currentValue);

  readers.set(spec.key, () => {
    const trimmed = String(input.value).trim();
    if (!trimmed) {
      return null;
    }
    return spec.kind === "number" ? Number(trimmed) : trimmed;
  });

  inputWrap.appendChild(input);
  if (spec.kind === "file" || spec.kind === "folder") {
    const browseBtn = el(doc, "button", "btn btn-small btn-browse", "Browse…");
    browseBtn.type = "button";
    browseBtn.addEventListener("click", () => handlers.onBrowsePath(spec, input));
    inputWrap.appendChild(browseBtn);
  }
  row.appendChild(inputWrap);
  return row;
}

/**
 * Build the grouped settings form section.
 * @param {any} doc
 * @param {Record<string, any>} model
 * @param {Record<string, any>} handlers
 * @returns {any}
 */
function buildSettingsSection(doc, model, handlers) {
  const sec = el(doc, "section", "settings-section tool-settings-section");
  sec.appendChild(el(doc, "h3", "pane-heading", "Tool Settings"));
  const errorBox = el(doc, "p", "validation-error");
  errorBox.hidden = true;
  sec.appendChild(errorBox);

  /** @type {Map<string, () => any>} */
  const readers = new Map();
  const values = model.settingsValues || {};
  const groups = groupSettingsSpecs(model.settings, model.collapsedGroups);

  for (const grp of groups) {
    const details = el(doc, "details", "settings-group");
    details.open = !grp.collapsed;
    details.appendChild(el(doc, "summary", "settings-group-title", grp.group));
    const body = el(doc, "div", "settings-group-body");
    for (const spec of grp.items) {
      body.appendChild(
        buildSettingField(doc, spec, values[spec.key], readers, handlers),
      );
    }
    details.appendChild(body);
    sec.appendChild(details);
  }

  const saveBtn = el(doc, "button", "btn btn-primary btn-save-settings", "Save Settings");
  saveBtn.type = "button";
  saveBtn.addEventListener("click", () => {
    /** @type {Record<string, any>} */
    const nextValues = {};
    for (const spec of model.settings) {
      const reader = /** @type {() => any} */ (readers.get(spec.key));
      const raw = reader();
      const err = validateSettingValue(spec, raw);
      if (err) {
        errorBox.textContent = err;
        errorBox.hidden = false;
        return;
      }
      nextValues[spec.key] = raw;
    }
    errorBox.hidden = true;
    handlers.onSaveSettings(nextValues);
  });
  sec.appendChild(saveBtn);
  return sec;
}

/**
 * Build the native-managed secrets section (no secret bytes ever touch JS).
 * @param {any} doc
 * @param {Record<string, any>[]} secrets
 * @param {Record<string, any>} statuses
 * @param {Record<string, any>} handlers
 * @returns {any}
 */
function buildSecretsSection(doc, secrets, statuses, handlers) {
  const sec = el(doc, "section", "settings-section secrets-section");
  sec.appendChild(el(doc, "h3", "pane-heading", "Credentials"));

  for (const secret of secrets) {
    const card = el(doc, "div", "secret-card");
    const status = statuses?.[secret.id];
    const configured = status?.configured === true;

    const head = el(doc, "div", "secret-card-head");
    head.append(
      el(doc, "strong", "secret-label", String(secret.label)),
      el(
        doc,
        "span",
        configured ? "badge badge-ok" : "badge badge-pending",
        configured ? "Configured" : "Not set",
      ),
    );
    card.appendChild(head);

    if (secret.help) {
      card.appendChild(el(doc, "p", "muted-note", String(secret.help)));
    }

    const actions = el(doc, "div", "secret-actions");
    const editBtn = el(
      doc,
      "button",
      "btn btn-small btn-secret-edit",
      configured ? "Update…" : "Set…",
    );
    editBtn.type = "button";
    editBtn.addEventListener("click", () => handlers.onEditSecret(secret));
    actions.appendChild(editBtn);

    if (configured) {
      const clearBtn = el(
        doc,
        "button",
        "btn btn-small btn-danger btn-secret-clear",
        "Clear",
      );
      clearBtn.type = "button";
      clearBtn.addEventListener("click", () => handlers.onClearSecret(secret));
      actions.appendChild(clearBtn);
    }

    card.appendChild(actions);
    sec.appendChild(card);
  }
  return sec;
}

/**
 * Build the TOML boolean switches section.
 * @param {any} doc
 * @param {Record<string, any>[]} switches
 * @param {Record<string, boolean>} values
 * @param {Record<string, any>} handlers
 * @returns {any}
 */
function buildTomlSwitchesSection(doc, switches, values, handlers) {
  const sec = el(doc, "section", "settings-section toml-switches-section");
  sec.appendChild(el(doc, "h3", "pane-heading", "Configuration Switches"));
  /** @type {Map<string, any>} */
  const inputs = new Map();

  for (const spec of switches) {
    const row = el(doc, "div", "setting-row");
    const label = el(doc, "label", "checkbox-label");
    const input = el(doc, "input", "toml-switch-checkbox");
    input.type = "checkbox";
    input.checked =
      typeof values?.[spec.id] === "boolean"
        ? values[spec.id]
        : Boolean(spec.default);
    inputs.set(spec.id, input);
    label.append(input, el(doc, "span", "", String(spec.label)));
    row.appendChild(label);
    if (spec.help) {
      row.appendChild(el(doc, "p", "muted-note", String(spec.help)));
    }
    sec.appendChild(row);
  }

  const saveBtn = el(
    doc,
    "button",
    "btn btn-primary btn-save-toml",
    "Save Switches",
  );
  saveBtn.type = "button";
  saveBtn.addEventListener("click", () => {
    /** @type {Record<string, boolean>} */
    const next = {};
    for (const [id, input] of inputs.entries()) {
      next[id] = Boolean(input.checked);
    }
    handlers.onSaveTomlSwitches(next);
  });
  sec.appendChild(saveBtn);
  return sec;
}

/**
 * Render the Settings view into `container`.
 * @param {any} container
 * @param {Record<string, any>} model
 * @param {Record<string, any>} handlers
 * @param {any} [doc]
 */
export function renderSettingsView(container, model, handlers, doc) {
  const header = el(doc, "div", "settings-header");
  header.appendChild(el(doc, "h2", "pane-title", "Settings"));
  const closeBtn = el(doc, "button", "btn btn-small btn-close-settings", "Done");
  closeBtn.type = "button";
  closeBtn.addEventListener("click", () => handlers.onClose());
  header.appendChild(closeBtn);

  /** @type {any[]} */
  const children = [header];

  const notifSec = el(doc, "section", "settings-section notifications-section");
  notifSec.appendChild(el(doc, "h3", "pane-heading", "Notifications"));
  const notifLabel = el(doc, "label", "checkbox-label");
  const notifInput = el(doc, "input", "notif-checkbox");
  notifInput.type = "checkbox";
  notifInput.checked = model.notificationsAllowed !== false;
  notifInput.addEventListener("change", () =>
    handlers.onToggleNotifications(Boolean(notifInput.checked)),
  );
  notifLabel.append(
    notifInput,
    el(doc, "span", "", "Show desktop notifications when jobs finish"),
  );
  notifSec.appendChild(notifLabel);
  children.push(notifSec);

  if (Array.isArray(model.settings) && model.settings.length > 0) {
    children.push(buildSettingsSection(doc, model, handlers));
  }
  if (Array.isArray(model.secrets) && model.secrets.length > 0) {
    children.push(
      buildSecretsSection(doc, model.secrets, model.secretStatuses, handlers),
    );
  }
  if (Array.isArray(model.tomlSwitches) && model.tomlSwitches.length > 0) {
    children.push(
      buildTomlSwitchesSection(
        doc,
        model.tomlSwitches,
        model.tomlSwitchValues || {},
        handlers,
      ),
    );
  }

  container.replaceChildren(...children);
}

/**
 * Build the SettingsView render model from `manifest` and `secretStatuses`.
 * @param {Record<string, any> | null} manifest
 * @param {Record<string, any>} secretStatuses
 * @returns {Record<string, any>}
 */
export function buildSettingsModel(manifest, secretStatuses) {
  return {
    settings: manifest?.settings ?? [],
    settingsValues: manifest?.settings_values ?? {},
    collapsedGroups: manifest?.collapsed_groups ?? [],
    secrets: manifest?.secrets ?? [],
    secretStatuses,
    tomlSwitches: manifest?.toml_switches ?? [],
    tomlSwitchValues: manifest?.toml_switch_values ?? {},
    notificationsAllowed: manifest?.notifications_allowed !== false,
  };
}

/**
 * Identify which editable settings section owns `target`, or `null` when it is
 * outside the editable forms (for example the notifications checkbox).
 * @param {any} container
 * @param {any} target
 * @returns {"tool" | "toml" | null}
 */
export function detectDirtySection(container, target) {
  if (!target || target.classList?.contains?.("notif-checkbox")) {
    return null;
  }
  const toolSec = container.querySelector(".tool-settings-section");
  if (toolSec?.contains(target)) {
    return "tool";
  }
  const tomlSec = container.querySelector(".toml-switches-section");
  if (tomlSec?.contains(target)) {
    return "toml";
  }
  return null;
}

/**
 * Replace the contents of one settings section in place without disturbing sibling sections.
 * @param {any} container
 * @param {"notifications" | "tool" | "secrets" | "toml"} section
 * @param {Record<string, any>} model
 * @param {Record<string, any>} handlers
 * @param {any} doc
 */
export function updateSettingsSection(container, section, model, handlers, doc) {
  if (section === "notifications") {
    const notifInput = container.querySelector(".notif-checkbox");
    if (notifInput) {
      notifInput.checked = model.notificationsAllowed !== false;
    }
    return;
  }
  const specs = {
    tool: [".tool-settings-section", () => buildSettingsSection(doc, model, handlers)],
    secrets: [
      ".secrets-section",
      () => buildSecretsSection(doc, model.secrets, model.secretStatuses, handlers),
    ],
    toml: [
      ".toml-switches-section",
      () =>
        buildTomlSwitchesSection(
          doc,
          model.tomlSwitches,
          model.tomlSwitchValues || {},
          handlers,
        ),
    ],
  };
  const entry = specs[section];
  const existing = entry ? container.querySelector(entry[0]) : null;
  if (existing) {
    const fresh = entry[1]();
    existing.replaceChildren(...Array.from(fresh.children));
  }
}
