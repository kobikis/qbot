import { Navigate, Route, Routes } from "react-router";
import ChatPage from "@/pages/chat/page";
import InboxPage from "@/pages/inbox/page";
import NotesPage from "@/pages/notes/page";
import SchedulesPage from "@/pages/schedules/page";
import SettingsPage from "@/pages/settings/page";
import SkillsPage from "@/pages/skills/page";
import TodosPage from "@/pages/todos/page";
import WatchesPage from "@/pages/watches/page";

/**
 * One route per place in the sidebar (nav-items.ts). Each place's page owns everything under its
 * path (`notes/*`), so a place adds its own sub-pages with a nested <Routes> in its page and this
 * file doesn't change.
 */
export function AppRoutes() {
  return (
    <Routes>
      <Route index element={<Navigate to="/chat" replace />} />
      <Route path="chat/*" element={<ChatPage />} />
      <Route path="notes/*" element={<NotesPage />} />
      <Route path="todos/*" element={<TodosPage />} />
      <Route path="schedules/*" element={<SchedulesPage />} />
      <Route path="watches/*" element={<WatchesPage />} />
      <Route path="inbox/*" element={<InboxPage />} />
      <Route path="skills/*" element={<SkillsPage />} />
      <Route path="settings/*" element={<SettingsPage />} />
      <Route path="*" element={<Navigate to="/chat" replace />} />
    </Routes>
  );
}
