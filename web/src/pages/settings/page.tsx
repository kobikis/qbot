import { Navigate, NavLink, Route, Routes } from "react-router";
import { Page } from "@/components/shell/page";
import { cn } from "@/lib/utils";
import { SETTINGS_SECTIONS } from "./sections";

/** Settings: the sections in ./sections/, listed beside the open one. */
export default function SettingsPage() {
  const first = SETTINGS_SECTIONS[0];
  return (
    <Page title="Settings" className="flex flex-col gap-6 md:flex-row md:gap-8">
      <nav aria-label="Settings" className="md:w-44 md:shrink-0">
        <ul className="m-0 flex list-none gap-0.5 overflow-x-auto p-0 md:flex-col">
          {SETTINGS_SECTIONS.map((section) => (
            <li key={section.id}>
              <NavLink
                to={`/settings/${section.id}`}
                className={({ isActive }) =>
                  cn(
                    "flex h-8 items-center rounded-lg px-2.5 text-sm whitespace-nowrap text-sidebar-foreground no-underline hover:bg-accent hover:text-foreground",
                    isActive && "bg-accent font-medium text-foreground",
                  )
                }
              >
                {section.title}
              </NavLink>
            </li>
          ))}
        </ul>
      </nav>
      <div className="min-w-0 max-w-2xl flex-1">
        <Routes>
          {first !== undefined && <Route index element={<Navigate to={`/settings/${first.id}`} replace />} />}
          {SETTINGS_SECTIONS.map((section) => (
            <Route
              key={section.id}
              path={`${section.id}/*`}
              element={
                <section aria-labelledby={`settings-${section.id}`} className="flex flex-col gap-5">
                  <h2 id={`settings-${section.id}`} className="m-0 text-lg font-semibold">
                    {section.title}
                  </h2>
                  <section.Component />
                </section>
              }
            />
          ))}
        </Routes>
      </div>
    </Page>
  );
}
