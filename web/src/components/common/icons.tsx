// Inline icon set drawn on a shared 16x16 grid with a 1.5px rounded stroke.
// Icons are hidden from assistive technology; controls must supply an
// accessible label and tooltip, which IconButton enforces.

import type { ButtonHTMLAttributes, ReactNode, Ref } from "react";

/** Icon geometry on a 16x16 grid. */
const PATHS = {
  /** Left arrow. */
  back: <path d="M13 8H3M7 4 3 8l4 4" />,
  /** Clockwise circular arrow. */
  refresh: <path d="M13.6 10.1A6 6 0 1 1 12.2 3.8L14 5.6M14 2v3.6h-3.6" />,
  /** Pencil. */
  edit: <path d="M10.8 2.7 13.3 5.2 5.3 13.2H2.8v-2.5zM9.3 4.2l2.5 2.5" />,
  /** Box with outward corner arrow. */
  open: <path d="M9.5 2.5h4v4M13.5 2.5 7.5 8.5M11.5 9.5v4h-9v-9h4" />,
  /** Cross. */
  close: <path d="m4 4 8 8M12 4l-8 8" />,
  /** Three horizontal dots. */
  more: (
    <g fill="currentColor" stroke="none">
      <circle cx="3.5" cy="8" r="1.25" />
      <circle cx="8" cy="8" r="1.25" />
      <circle cx="12.5" cy="8" r="1.25" />
    </g>
  ),
  /** Right-pointing chevron (rotated when expanded). */
  chevron: <path d="M6 3.5 10.5 8 6 12.5" />,
  /** Single square. */
  maximize: <rect x="2.5" y="2.5" width="11" height="11" rx="1" />,
  /** Two overlapping squares. */
  restore: <path d="M2.5 5.5h8v8h-8zM5.5 5.5v-3h8v8h-3" />,
  /** Tray with recessed front rim. */
  inbox: <path d="M2.5 9h3l1 2h3l1-2h3M2.5 9v4.5h11V9l-2-5.5h-7z" />,
} satisfies Record<string, ReactNode>;

export type IconName = keyof typeof PATHS;

/** All icon names in declaration order. */
export const ICONS = Object.keys(PATHS) as IconName[];

/** Decorative inline icon sized by --icon; the wrapping control provides the accessible name. */
export function Icon({ name }: { name: IconName }) {
  return (
    <svg
      className="icon"
      viewBox="0 0 16 16"
      width="16"
      height="16"
      fill="none"
      stroke="currentColor"
      strokeWidth="1.5"
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      data-icon={name}
    >
      {PATHS[name]}
    </svg>
  );
}

interface IconButtonProps extends Omit<ButtonHTMLAttributes<HTMLButtonElement>, "aria-label" | "title" | "children"> {
  icon: IconName;
  /** Accessible name exposed via aria-label. */
  label: string;
  /** Tooltip text describing the action. */
  title: string;
  /** Add a standard button border when placed alongside bordered buttons. */
  bordered?: boolean;
  ref?: Ref<HTMLButtonElement>;
}

/** Icon-only button requiring an accessible label and tooltip. */
export function IconButton(props: IconButtonProps) {
  const { icon, label, title, bordered = false, className, type = "button", ref, ...rest } = props;
  const classes = ["icon-button", bordered ? "button" : "", className ?? ""].filter(Boolean).join(" ");
  return (
    <button ref={ref} type={type} className={classes} aria-label={label} title={title} {...rest}>
      <Icon name={icon} />
    </button>
  );
}
