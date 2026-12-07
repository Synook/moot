// Read-only display of runtime property values in the object browser table.
// Renders strings unquoted, objects as `ObjChip`s, and lists/dicts as structured rows
// (truncating collections after `SHOWN_ITEMS` with an inline expand button; nested collections render as JSON).

import { useState } from "react";
import { isObjValue, type ObjId, type Value } from "../../moot";
import { ObjChip } from "./ObjChip";
import editorStyles from "./ValueEditor.module.css";
import styles from "./ValueView.module.css";

/** Runtime value kind used to choose display and editor controls. */
export type ValueKind = "string" | "number" | "boolean" | "null" | "list" | "dict" | "obj";

/** Character length threshold above which strings open in the editor pane by default. */
export const LONG_TEXT = 200;

/** Number of list items or dict entries shown before collapsing the remainder. */
export const SHOWN_ITEMS = 10;

export function kindOf(value: Value | undefined): ValueKind {
  if (value === null || value === undefined) return "null";
  if (typeof value === "string") return "string";
  if (typeof value === "number") return "number";
  if (typeof value === "boolean") return "boolean";
  if (Array.isArray(value)) return "list";
  return isObjValue(value) ? "obj" : "dict";
}

/** Returns true for multi-line strings or strings longer than `LONG_TEXT` characters. */
export function isLongText(value: Value | undefined): value is string {
  return typeof value === "string" && (value.includes("\n") || value.length > LONG_TEXT);
}

/** Renders a runtime property value for table cells. */
export function ValueView({ value }: { value: Value }) {
  switch (kindOf(value)) {
    case "list":
      return <ListView items={value as Value[]} />;
    case "dict":
      return <DictView dict={value as Record<string, Value>} />;
    default:
      return <ItemView value={value} />;
  }
}

/** Renders a scalar value or nested collection (nested lists and dicts render as single-line JSON). */
function ItemView({ value }: { value: Value }) {
  switch (kindOf(value)) {
    case "string": {
      const text = value as string;
      if (!text) return <span className={editorStyles.marker}>empty</span>;
      const lines = text.split("\n").length;
      return (
        <span className={editorStyles.text} title={text}>
          <span className={editorStyles.firstLine}>{text.split("\n")[0] || " "}</span>
          {lines > 1 && <span className={editorStyles.more}>{lines} lines</span>}
        </span>
      );
    }
    case "null":
      return <span className={editorStyles.marker}>null</span>;
    case "obj":
      return <ObjChip id={(value as { __obj__: ObjId }).__obj__} />;
    default: {
      const json = JSON.stringify(value);
      return (
        <code className={editorStyles.json} title={json}>
          {json}
        </code>
      );
    }
  }
}

/** Inline button expanding truncated collection items. */
function More({ count, onShow }: { count: number; onShow: () => void }) {
  return (
    <button type="button" className={`link ${styles.moreItems}`} onClick={onShow}>
      and {count} more
    </button>
  );
}

function ListView({ items }: { items: Value[] }) {
  const [all, setAll] = useState(false);
  if (items.length === 0) {
    return (
      <span className={editorStyles.marker} title="An empty list">
        []
      </span>
    );
  }
  const shown = all ? items : items.slice(0, SHOWN_ITEMS);
  return (
    <div className={styles.list}>
      <ul className={styles.items}>
        {shown.map((item, i) => (
          <li key={i} data-kind={kindOf(item)}>
            <ItemView value={item} />
          </li>
        ))}
      </ul>
      {shown.length < items.length && <More count={items.length - shown.length} onShow={() => setAll(true)} />}
    </div>
  );
}

function DictView({ dict }: { dict: Record<string, Value> }) {
  const [all, setAll] = useState(false);
  const entries = Object.entries(dict);
  if (entries.length === 0) {
    return (
      <span className={editorStyles.marker} title="An empty dict">
        {"{}"}
      </span>
    );
  }
  const shown = all ? entries : entries.slice(0, SHOWN_ITEMS);
  return (
    <div className={styles.list}>
      <dl className={styles.dict}>
        {shown.map(([key, item]) => (
          <div key={key} className={styles.entry} data-kind={kindOf(item)}>
            <dt title={key}>{key}</dt>
            <dd>
              <ItemView value={item} />
            </dd>
          </div>
        ))}
      </dl>
      {shown.length < entries.length && <More count={entries.length - shown.length} onShow={() => setAll(true)} />}
    </div>
  );
}
