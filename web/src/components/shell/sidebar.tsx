import { LogOut } from "lucide-react";
import { NavLink } from "react-router";
import { cn } from "@/lib/utils";
import { QbotName } from "./logo";
import { NAV_ITEMS, SETTINGS_ITEM, type NavItem } from "./nav-items";

/**
 * The app shell's sidebar (software-factory's look): qbot's name, the places, then Settings and
 * Sign out at the bottom. At phone width it is a bar across the top.
 */
export function Sidebar({ onSignOut }: { onSignOut: () => void }) {
  return (
    <aside
      aria-label="qbot"
      className="sticky top-0 z-10 flex shrink-0 flex-col gap-3 border-b border-border bg-sidebar px-3 py-3 md:h-dvh md:w-sidebar md:gap-[18px] md:border-r md:border-b-0 md:py-3.5"
    >
      <div className="px-1.5 py-1">
        <QbotName />
      </div>
      <nav aria-label="Main" className="flex min-w-0 grow flex-col gap-[18px]">
        <ul className="m-0 flex list-none gap-0.5 overflow-x-auto p-0 md:flex-col md:overflow-visible">
          {NAV_ITEMS.map((item) => (
            <Place key={item.href} item={item} />
          ))}
        </ul>
        <div className="hidden grow md:block" />
        <ul className="m-0 flex list-none gap-0.5 p-0 md:flex-col">
          <Place item={SETTINGS_ITEM} />
          <li>
            <button type="button" onClick={onSignOut} className={PLACE_CLASSES}>
              <span className="flex items-center gap-2.5">
                <LogOut aria-hidden className="size-4 shrink-0" strokeWidth={1.8} />
                Sign out
              </span>
            </button>
          </li>
        </ul>
      </nav>
    </aside>
  );
}

const PLACE_CLASSES =
  "flex h-[34px] w-full items-center rounded-lg bg-transparent px-2.5 text-sm whitespace-nowrap text-sidebar-foreground no-underline hover:bg-accent hover:text-foreground";

function Place({ item }: { item: NavItem }) {
  const Icon = item.icon;
  return (
    <li>
      <NavLink to={item.href} className={({ isActive }) => cn(PLACE_CLASSES, isActive && "bg-accent font-medium text-foreground")}>
        <span className="flex items-center gap-2.5">
          <Icon aria-hidden className="size-4 shrink-0" strokeWidth={1.8} />
          {item.label}
        </span>
      </NavLink>
    </li>
  );
}
