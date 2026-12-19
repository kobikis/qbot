import { CalendarClock, CheckSquare, Eye, Inbox, MessageSquare, NotebookPen, Settings, Sparkles, type LucideIcon } from "lucide-react";

/** One of qbot's places in the sidebar. Each has its page in src/pages/ (see src/routes.tsx). */
export interface NavItem {
  readonly href: string;
  readonly label: string;
  readonly icon: LucideIcon;
}

export const NAV_ITEMS: readonly NavItem[] = [
  { href: "/chat", label: "Chat", icon: MessageSquare },
  { href: "/notes", label: "Notes", icon: NotebookPen },
  { href: "/todos", label: "To-dos", icon: CheckSquare },
  { href: "/schedules", label: "Schedules", icon: CalendarClock },
  { href: "/watches", label: "Watches", icon: Eye },
  { href: "/inbox", label: "Inbox", icon: Inbox },
  { href: "/skills", label: "Skills", icon: Sparkles },
];

/** At the bottom of the sidebar. */
export const SETTINGS_ITEM: NavItem = { href: "/settings", label: "Settings", icon: Settings };

/** Whether the page at `pathname` belongs to the place: /notes/12 belongs to Notes. */
export function isActiveNavItem(item: NavItem, pathname: string): boolean {
  return pathname === item.href || pathname.startsWith(`${item.href}/`);
}
