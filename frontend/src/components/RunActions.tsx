import { useState } from "react";
import { Popover } from "./Popover";
import type { RunAction } from "./useRunActions";

/** The actions as toolbar buttons; one with a panel opens it below its button. */
export function ActionButtons({ actions }: { actions: RunAction[] }) {
  return (
    <>
      {actions.filter((a) => !a.menuOnly).map((a) => {
        const className = a.style ? `button ${a.style}` : "button";
        if (a.panel) {
          return (
            <Popover key={a.key} label={`${a.label} ▾`} title={a.title} disabled={a.disabled} align="right">
              {a.panel}
            </Popover>
          );
        }
        return (
          <button key={a.key} className={className} disabled={a.disabled} title={a.title} onClick={a.run}>
            {a.label}
          </button>
        );
      })}
    </>
  );
}

interface MenuProps {
  actions: RunAction[];
  heading: string; // what the actions apply to, e.g. "3 runs"
  close: () => void;
}

/** The actions as a menu (the content of the right-click menu). Choosing one with a panel shows
 * that panel in the menu's place; any other runs and closes the menu. */
export function ActionMenu({ actions, heading, close }: MenuProps) {
  const [openKey, setOpenKey] = useState<string | null>(null);
  const open = actions.find((a) => a.key === openKey && a.panel && !a.disabled);
  if (open?.panel) return <>{open.panel(close)}</>;
  return (
    <div className="menu-list">
      <div className="menu-heading small-heading">{heading}</div>
      {actions.map((a) => (
        <button
          key={a.key}
          className={a.style === "danger" ? "menu-item danger" : "menu-item"}
          disabled={a.disabled}
          title={a.title}
          onClick={() => {
            if (a.panel) return setOpenKey(a.key);
            close();
            a.run?.();
          }}
        >
          {a.panel ? `${a.label} ▸` : a.label}
        </button>
      ))}
    </div>
  );
}
