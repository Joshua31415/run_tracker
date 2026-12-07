import type { ReactNode } from "react";
import "./Panel.css";

interface Props {
  title: ReactNode;
  actions?: ReactNode; // shown at the right of the title
  className?: string;
  children: ReactNode;
}

/** The bordered box with a title that every panel on a page sits in. */
export function Panel({ title, actions, className, children }: Props) {
  return (
    <section className={className ? `panel ${className}` : "panel"}>
      <header className="panel-header">
        <h5>{title}</h5>
        {actions}
      </header>
      {children}
    </section>
  );
}
