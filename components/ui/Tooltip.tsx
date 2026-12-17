"use client";

import { cloneElement, useEffect, useId, useState, type ReactElement } from "react";

type TooltipProps = {
  content: string;
  children: ReactElement<{ "aria-describedby"?: string }>;
};

export function Tooltip({ content, children }: TooltipProps) {
  const id = useId();
  const [hover, setHover] = useState(false);
  const [focus, setFocus] = useState(false);
  const visible = hover || focus;
  const description = children.props["aria-describedby"];

  useEffect(() => {
    if (!visible) return;
    function dismiss(event: KeyboardEvent) {
      if (event.key === "Escape") {
        setHover(false);
        setFocus(false);
      }
    }
    document.addEventListener("keydown", dismiss);
    return () => document.removeEventListener("keydown", dismiss);
  }, [visible]);

  return (
    <span
      className="relative inline-flex"
      onMouseEnter={() => setHover(true)}
      onMouseLeave={() => setHover(false)}
      onFocus={() => setFocus(true)}
      onBlur={() => setFocus(false)}
    >
      {cloneElement(children, { "aria-describedby": description ? `${description} ${id}` : id })}
      <span
        id={id}
        role="tooltip"
        hidden={!visible}
        className="absolute bottom-full left-1/2 z-50 w-max max-w-56 -translate-x-1/2 pb-2"
      >
        <span className="block rounded-md bg-foreground px-2 py-1 text-xs text-background shadow-sm">
          {content}
        </span>
      </span>
    </span>
  );
}
